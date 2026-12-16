variable "project_id" {
  description = "GCP project ID"
  type        = string
}

variable "region" {
  description = "GCP region for all resources"
  type        = string
  default     = "us-central1"
}

# Derived image paths — resolved at plan time via locals in artifact_registry.tf
# Override these only if you push images to a different registry.
variable "app_image" {
  description = "Container image for the single-process AI Almanac app (API + bundled SPA)"
  type        = string
  default     = ""
}

variable "romp_image" {
  description = "ROMP worker image (used directly by Cloud Batch, not Cloud Run)"
  type        = string
  default     = ""
}

variable "db_tier" {
  description = "Cloud SQL machine tier (db-f1-micro for dev, db-g1-small for prod)"
  type        = string
  default     = "db-f1-micro"
}

# ---------------------------------------------------------------------------
# Cloud Run scaling
# Cloud SQL runs 24/7 regardless, so keeping one backend instance warm costs
# little on top of the fixed DB floor and removes the cold-start wait where the
# frontend loads before the backend is up.
# ---------------------------------------------------------------------------

variable "backend_min_instances" {
  description = "Minimum warm backend instances in production (1 avoids cold starts)."
  type        = number
  default     = 1
}

variable "backend_max_instances" {
  description = "Maximum backend instances in production (caps runaway autoscale cost)."
  type        = number
  default     = 4
}

variable "staging_backend_min_instances" {
  description = "Minimum warm staging backend instances (0 lets staging scale to zero)."
  type        = number
  default     = 0
}

variable "staging_backend_max_instances" {
  description = "Maximum staging backend instances."
  type        = number
  default     = 2
}

variable "db_password" {
  description = "Password for the almanac-backend Cloud SQL user"
  type        = string
  sensitive   = true
}

variable "custom_domain" {
  description = "Prod domain served by the shared LB (SPA + API, same origin). Leave empty to skip the prod cert/routing."
  type        = string
  default     = ""
}

variable "frontend_url" {
  description = "Frontend Cloud Run URL for CORS allowlist. Set after first deploy if unknown."
  type        = string
  default     = ""
}

# ---------------------------------------------------------------------------
# Auth (shared mode, auth_mode=globus)
# Identities are admitted by valid Globus token; these allow-lists grant admin.
# At least one of admin_emails / admin_subjects must be set or the backend
# refuses to start in shared mode.
# ---------------------------------------------------------------------------

variable "admin_emails" {
  description = "Comma-separated admin emails (Globus identity emails)."
  type        = string
  default     = ""
}

variable "admin_subjects" {
  description = "Comma-separated admin Globus subjects (OIDC sub)."
  type        = string
  default     = ""
}

variable "admin_groups" {
  description = "Comma-separated Globus group UUIDs whose members are admins. Membership is managed in the Globus UI, so admin changes need no redeploy. Requires the Groups view scope as a dependent of the API scope."
  type        = string
  default     = ""
}

variable "staging_custom_domain" {
  description = "Custom domain for the staging frontend. Leave empty to skip."
  type        = string
  default     = "staging.ai-almanac.org"
}

variable "staging_frontend_url" {
  description = "Staging frontend origin for the staging backend CORS allowlist."
  type        = string
  default     = "https://staging.ai-almanac.org"
}

variable "scheduler_tick_enabled" {
  description = "Tick prod's forecast schedules from Cloud Scheduler (README, \"Forecast scheduler tick\")."
  type        = bool
  default     = false
}

variable "staging_scheduler_tick_enabled" {
  description = "Tick staging's forecast schedules from Cloud Scheduler (README, \"Forecast scheduler tick\")."
  type        = bool
  default     = false
}

variable "staging_db_password" {
  description = "Password for the staging Cloud SQL user. Defaults to db_password when empty."
  type        = string
  sensitive   = true
  default     = ""
}

variable "staging_job_output_retention_days" {
  description = "Days before staging job output files are automatically deleted from GCS"
  type        = number
  default     = 30
}

variable "staging_upload_retention_days" {
  description = "Days before staging uploads are automatically deleted from GCS"
  type        = number
  default     = 30
}

variable "llm_base_url" {
  description = "OpenAI-compatible base URL for the backend chat assistant. Leave empty to disable chat."
  type        = string
  default     = "https://openrouter.ai/api/v1/"
}

variable "llm_model" {
  description = "Model name sent to the configured LLM provider."
  type        = string
  default     = "anthropic/claude-haiku-4-5"
}

variable "enable_run_code" {
  description = "Whether the chat assistant may use the run_code tool."
  type        = bool
  default     = true
}

variable "enable_run_code_sandbox" {
  description = "Whether the chat assistant may use the run_code_sandbox tool."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------------------
# Job runner / data config
# ---------------------------------------------------------------------------

variable "job_runner" {
  description = "Default job runner for deployments without a Batch override."
  validation {
    condition     = var.job_runner != "aws_batch"
    error_message = "Configure AWS Batch per environment with aws_batch so rollbacks can retain routing."
  }
  type    = string
  default = "modal"
}

variable "aws_batch" {
  description = "Per-environment AWS stack outputs. Keep configured but disabled while draining jobs."
  type = map(object({
    enabled = optional(bool, false)
    config = object({
      region    = string
      role_arn  = string
      bucket    = string
      cpu_queue = string
      gpu_queue = string
      benchmark = string
      blend     = string
      forecast  = string
      rollout   = string
    })
  }))
  default = {}
  validation {
    condition = alltrue([for env, entry in var.aws_batch :
      contains(["staging", "prod"], env) &&
      endswith(entry.config.role_arn, "/almanac-${env}-submit") &&
      startswith(entry.config.bucket, "almanac-${env}-requests-") &&
      alltrue([for value in values(entry.config) : length(trimspace(value)) > 0])
    ])
    error_message = "Use the complete cloud_run_config output for the matching staging or prod environment."
  }
}

variable "code_sandbox" {
  description = "Where workspace run_code runs: 'modal' (network-blocked Modal Sandbox) or 'off'."
  type        = string
  default     = "modal"

  validation {
    condition     = contains(["off", "modal"], var.code_sandbox)
    error_message = "code_sandbox must be one of off, modal."
  }
}

# ---------------------------------------------------------------------------
# Monitoring (monitoring.tf)
# ---------------------------------------------------------------------------

variable "alert_email" {
  description = "Address that receives uptime, 5xx, and Cloud SQL alerts."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}
