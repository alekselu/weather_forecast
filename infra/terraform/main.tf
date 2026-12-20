data "openstack_images_image_v2" "ubuntu" {
  name        = var.image_name
  most_recent = true
}

data "openstack_networking_network_v2" "student" {
  name = var.network_name
}

data "openstack_networking_network_v2" "external" {
  count = var.external_network_name != "" ? 1 : 0
  name  = var.external_network_name
}

resource "openstack_compute_keypair_v2" "generated" {
  count      = var.keypair_name == "" ? 1 : 0
  name       = "${var.name_prefix}-key"
  public_key = file(var.ssh_public_key_path)
}

locals {
  keypair = var.keypair_name != "" ? var.keypair_name : openstack_compute_keypair_v2.generated[0].name
}

resource "openstack_networking_secgroup_v2" "cluster" {
  name        = "${var.name_prefix}-sg"
  description = "Weather forecast k0s cluster"
}

resource "openstack_networking_secgroup_rule_v2" "ssh" {
  for_each          = toset(var.vpn_cidrs)
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 22
  port_range_max    = 22
  remote_ip_prefix  = each.value
  security_group_id = openstack_networking_secgroup_v2.cluster.id
}

resource "openstack_networking_secgroup_rule_v2" "k8s_api" {
  for_each          = toset(var.vpn_cidrs)
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 6443
  port_range_max    = 6443
  remote_ip_prefix  = each.value
  security_group_id = openstack_networking_secgroup_v2.cluster.id
}

resource "openstack_networking_secgroup_rule_v2" "http_nodeport" {
  for_each          = toset(var.vpn_cidrs)
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 30080
  port_range_max    = 30080
  remote_ip_prefix  = each.value
  security_group_id = openstack_networking_secgroup_v2.cluster.id
}

resource "openstack_networking_secgroup_rule_v2" "internal_all" {
  direction         = "ingress"
  ethertype         = "IPv4"
  remote_group_id   = openstack_networking_secgroup_v2.cluster.id
  security_group_id = openstack_networking_secgroup_v2.cluster.id
}

resource "openstack_compute_instance_v2" "control" {
  name            = "${var.name_prefix}-cp"
  image_id        = var.boot_volume_gb == 0 ? data.openstack_images_image_v2.ubuntu.id : null
  flavor_name     = var.control_flavor
  key_pair        = local.keypair
  security_groups = [openstack_networking_secgroup_v2.cluster.name]

  network {
    uuid = data.openstack_networking_network_v2.student.id
  }

  dynamic "block_device" {
    for_each = var.boot_volume_gb > 0 ? [var.boot_volume_gb] : []
    content {
      uuid                  = data.openstack_images_image_v2.ubuntu.id
      source_type           = "image"
      destination_type      = "volume"
      volume_size           = block_device.value
      boot_index            = 0
      delete_on_termination = true
    }
  }
}

resource "openstack_compute_instance_v2" "worker" {
  count           = var.worker_count
  name            = "${var.name_prefix}-worker-${count.index + 1}"
  image_id        = var.boot_volume_gb == 0 ? data.openstack_images_image_v2.ubuntu.id : null
  flavor_name     = var.worker_flavor
  key_pair        = local.keypair
  security_groups = [openstack_networking_secgroup_v2.cluster.name]

  network {
    uuid = data.openstack_networking_network_v2.student.id
  }

  dynamic "block_device" {
    for_each = var.boot_volume_gb > 0 ? [var.boot_volume_gb] : []
    content {
      uuid                  = data.openstack_images_image_v2.ubuntu.id
      source_type           = "image"
      destination_type      = "volume"
      volume_size           = block_device.value
      boot_index            = 0
      delete_on_termination = true
    }
  }
}

resource "openstack_networking_floatingip_v2" "control" {
  count = var.assign_floating_ip && var.reuse_floating_ip == "" && var.external_network_name != "" ? 1 : 0
  pool  = var.external_network_name
}

data "openstack_networking_port_v2" "control" {
  count      = var.assign_floating_ip && (var.reuse_floating_ip != "" || var.external_network_name != "") ? 1 : 0
  device_id  = openstack_compute_instance_v2.control.id
  network_id = data.openstack_networking_network_v2.student.id
}

resource "openstack_networking_floatingip_associate_v2" "control" {
  count       = length(data.openstack_networking_port_v2.control)
  floating_ip = var.reuse_floating_ip != "" ? var.reuse_floating_ip : openstack_networking_floatingip_v2.control[0].address
  port_id     = data.openstack_networking_port_v2.control[0].id
}
