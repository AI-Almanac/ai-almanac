# Ephemeral hosts need HTTPS to GCS, model weights and initialization archives.
# No inbound rules, listener, public service, SSH key or always-on NAT gateway.
data "aws_availability_zones" "available" {
  state = "available"
  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}

resource "aws_vpc" "batch" {
  cidr_block           = "10.89.0.0/16"
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "batch" {
  vpc_id = aws_vpc.batch.id
}

resource "aws_subnet" "batch" {
  for_each                = toset(data.aws_availability_zones.available.names)
  vpc_id                  = aws_vpc.batch.id
  availability_zone       = each.key
  cidr_block              = cidrsubnet(aws_vpc.batch.cidr_block, 8, index(data.aws_availability_zones.available.names, each.key))
  map_public_ip_on_launch = true
}

resource "aws_route_table" "batch" {
  vpc_id = aws_vpc.batch.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.batch.id
  }
}

resource "aws_route_table_association" "batch" {
  for_each       = aws_subnet.batch
  subnet_id      = each.value.id
  route_table_id = aws_route_table.batch.id
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id          = aws_vpc.batch.id
  service_name    = "com.amazonaws.${var.region}.s3"
  route_table_ids = [aws_route_table.batch.id]
}

resource "aws_security_group" "worker" {
  name   = local.name
  vpc_id = aws_vpc.batch.id
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
