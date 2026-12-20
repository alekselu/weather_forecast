variable "name_prefix" {
  type    = string
  default = "weather-forecast"
}

variable "image_name" {
  type    = string
  default = "ubuntu-24.04"
}

variable "control_flavor" {
  type    = string
  default = "m1.medium"
}

variable "worker_flavor" {
  type    = string
  default = "m1.medium"
}

variable "worker_count" {
  type    = number
  default = 2
  validation {
    condition     = var.worker_count >= 0 && floor(var.worker_count) == var.worker_count
    error_message = "Worker count must be a non-negative integer."
  }
}

variable "network_name" {
  type    = string
  default = "student-net"
}

variable "external_network_name" {
  type    = string
  default = ""
}

variable "boot_volume_gb" {
  type        = number
  default     = 0
  description = "Optional Cinder boot volume size in GiB. Zero uses the flavor root disk."
  validation {
    condition     = var.boot_volume_gb >= 0 && floor(var.boot_volume_gb) == var.boot_volume_gb
    error_message = "Boot volume size must be a non-negative integer."
  }
}

variable "keypair_name" {
  type        = string
  default     = ""
  description = "Existing OpenStack keypair to reuse. Empty creates weather-forecast-key."
}

variable "ssh_public_key_path" {
  type        = string
  default     = ""
  description = "Public key used only when creating a new keypair."
}

variable "vpn_cidrs" {
  type    = list(string)
  default = ["10.8.0.0/24", "185.216.204.168/32", "192.168.24.0/24"]
}

variable "assign_floating_ip" {
  type    = bool
  default = false
}

variable "reuse_floating_ip" {
  type        = string
  default     = ""
  description = "Existing unused floating IP address to associate, if known."
}
