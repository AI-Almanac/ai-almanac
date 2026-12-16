variable "aws_account_id" {
  type        = string
  description = "The only account this stack may modify."
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Supply the twelve digit account ID."
  }
}

variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "Choose staging or prod."
  }
}

variable "region" {
  type        = string
  default     = "us-east-1"
  description = "AWS region with capacity and quota for the chosen GPU type."
}

variable "google_project" {
  type = string
}

variable "images" {
  description = "Immutable ECR digests. Leave null to bootstrap the repositories before pushing images."
  type        = object({ cpu = string, gpu = string })
  default     = null
  validation {
    condition     = var.images == null ? true : alltrue([for digest in values(var.images) : can(regex("^sha256:[0-9a-f]{64}$", digest))])
    error_message = "Pin each image by sha256 digest."
  }
}

variable "mirror" {
  description = "Opt in with {} to bootstrap a private data mirror. Enable daily sync and worker reads independently after publishing the sync image."
  type = object({
    image_digest     = optional(string)
    schedule_enabled = optional(bool, false)
    read_enabled     = optional(bool, false)
  })
  default = null
  validation {
    condition = var.mirror == null ? true : (
      var.mirror.image_digest == null ? !var.mirror.schedule_enabled && !var.mirror.read_enabled :
      can(regex("^sha256:[0-9a-f]{64}$", var.mirror.image_digest))
    )
    error_message = "Supply an immutable mirror image digest before enabling sync or reads."
  }
}

variable "cpu_max_vcpus" {
  type    = number
  default = 16
  validation {
    condition     = var.cpu_max_vcpus >= 16 && floor(var.cpu_max_vcpus) == var.cpu_max_vcpus
    error_message = "Allow at least one 16-vCPU memory-optimized host."
  }
}

variable "gpu_max_hosts" {
  type        = number
  default     = 1
  description = "Target number of single-GPU hosts. Batch may temporarily add one more."
  validation {
    condition     = var.gpu_max_hosts >= 1 && floor(var.gpu_max_hosts) == var.gpu_max_hosts
    error_message = "Choose a positive whole number of GPU hosts."
  }
}

variable "gpu_instance_type" {
  type        = string
  default     = "g6e.2xlarge"
  description = "One approved host type. Batch must never fall back to a more expensive GPU."
  validation {
    condition     = contains(["g6e.2xlarge", "g6e.4xlarge", "g7e.2xlarge", "g7e.4xlarge", "p5.4xlarge"], var.gpu_instance_type)
    error_message = "Use a single-GPU G6e, G7e or P5 host with a supported memory profile."
  }
}

variable "monthly_budget_usd" {
  type        = number
  default     = null
  description = "Optional account-wide monthly cost alerts before credits. Use only in a dedicated account."
  validation {
    condition     = var.monthly_budget_usd == null ? true : var.monthly_budget_usd > 0
    error_message = "Choose a positive budget or leave it unset."
  }
}

locals {
  name    = "almanac-${var.environment}"
  tags    = { Application = "ai-almanac", Environment = var.environment }
  suffix  = var.environment == "prod" ? "" : "-staging"
  outputs = "almanac-job-outputs${local.suffix}-${var.google_project}"
  data    = "almanac-data-${var.google_project}"
  gpu = {
    "g6e.2xlarge" = { vcpus = 8, vram = 48, memory = 57344 }
    "g6e.4xlarge" = { vcpus = 16, vram = 48, memory = 65536 }
    "g7e.2xlarge" = { vcpus = 8, vram = 96, memory = 57344 }
    "g7e.4xlarge" = { vcpus = 16, vram = 96, memory = 65536 }
    "p5.4xlarge"  = { vcpus = 16, vram = 80, memory = 65536 }
  }[var.gpu_instance_type]
  models = yamldecode(file("${path.module}/../../src/ai_almanac/server/config/forecast_models.yaml")).models
  # Match ensemble_config and Modal when more than one member runs at once.
  model_vram = {
    for model in local.models : model.id => (
      try(model.ensemble, false) && min(coalesce(try(model.nensemble, null), 8), coalesce(try(model.nensemble_batch, null), 1)) > 1
      ? max(model.gpu_memory_gb, 80) : model.gpu_memory_gb
    )
  }
  hosts = {
    cpu = { types = ["r7i.4xlarge", "r6i.4xlarge", "r6a.4xlarge"], limit = var.cpu_max_vcpus, disk = 300, ami = "ECS_AL2023" }
    gpu = { types = [var.gpu_instance_type], limit = local.gpu.vcpus * var.gpu_max_hosts, disk = 500, ami = "ECS_AL2023_NVIDIA" }
  }
  workloads = {
    benchmark = { pool = "cpu", vcpu = 8, memory = 32768, hours = 6 }
    blend     = { pool = "cpu", vcpu = 16, memory = 65536, hours = 12 }
    forecast  = { pool = "cpu", vcpu = 8, memory = 65536, hours = 8 }
    # Leave memory for the OS and ECS agent on a 64 GiB host.
    rollout = { pool = "gpu", vcpu = 8, memory = local.gpu.memory, hours = 6 }
  }
}
