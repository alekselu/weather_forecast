output "control_name" {
  value = openstack_compute_instance_v2.control.name
}

output "control_internal_ip" {
  value = openstack_compute_instance_v2.control.network[0].fixed_ip_v4
}

output "control_floating_ip" {
  value = (
    var.assign_floating_ip && var.reuse_floating_ip != "" ? var.reuse_floating_ip :
    (length(openstack_networking_floatingip_v2.control) > 0 ? openstack_networking_floatingip_v2.control[0].address : "")
  )
}

output "worker_internal_ips" {
  value = [for w in openstack_compute_instance_v2.worker : w.network[0].fixed_ip_v4]
}

output "worker_names" {
  value = [for w in openstack_compute_instance_v2.worker : w.name]
}

output "keypair_name" {
  value = local.keypair
}

output "ansible_inventory" {
  value = templatefile("${path.module}/inventory.tftpl", {
    control_name = openstack_compute_instance_v2.control.name
    control_ip = (
      var.assign_floating_ip && var.reuse_floating_ip != "" ? var.reuse_floating_ip :
      (length(openstack_networking_floatingip_v2.control) > 0 ? openstack_networking_floatingip_v2.control[0].address : openstack_compute_instance_v2.control.network[0].fixed_ip_v4)
    )
    control_internal_ip = openstack_compute_instance_v2.control.network[0].fixed_ip_v4
    workers = [
      for idx, w in openstack_compute_instance_v2.worker : {
        name = w.name
        ip   = w.network[0].fixed_ip_v4
      }
    ]
  })
}

output "cluster_server_ids" {
  description = "Exact Nova instances owned by this Terraform state"
  value       = concat([openstack_compute_instance_v2.control.id], [for worker in openstack_compute_instance_v2.worker : worker.id])
}
