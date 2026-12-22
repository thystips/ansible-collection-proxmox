#!/usr/bin/python
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

DOCUMENTATION = '''
---
module: collect_kernel_info
short_description: Collect installed, booted and outdated Proxmox kernels
description:
    - Lists installed kernels under C(/lib/modules) and compares them with the
      currently booted kernel using C(dpkg) and C(uname).
options:
    lookup_packages:
        required: false
        default: true
        type: bool
        description:
            - Query C(dpkg-query) to map kernel directories to owning packages.
author:
    - ThysTips (@thystips)
'''

EXAMPLES = '''
- name: Collect kernel information without package lookup
  collect_kernel_info:
    lookup_packages: false
'''

import glob
import os
import re
import subprocess

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.text.converters import to_text


def main():
    module = AnsibleModule(
        argument_spec=dict(
            lookup_packages=dict(required=False, default=True, type='bool')
        ),
        supports_check_mode=True
    )

    params = module.params

    # Collect installed kernel directories, ignoring backups (.bak/.old),
    # non-directories and other entries that dpkg would misrank as newer.
    kernels = [
        kernel for kernel in glob.glob("/lib/modules/*")
        if os.path.isdir(kernel)
        and re.match(r"^[0-9].*[a-zA-Z0-9]$", os.path.basename(kernel))
        and not kernel.endswith((".bak", ".old"))
    ]

    # Identify path to the latest kernel
    latest_kernel = ""
    for kernel in kernels:
        if not latest_kernel:
            latest_kernel = kernel
            continue
        # These splits remove the path and get the base directory name, which
        # should be something like 5.4.78-1-pve, that we can compare
        right = latest_kernel.split("/")[-1]
        left = kernel.split("/")[-1]
        cmp_str = "gt"
        if subprocess.run(
                ["dpkg", "--compare-versions", left, cmp_str, right],
                capture_output=True, check=False).returncode == 0:
            latest_kernel = kernel

    booted_kernel = "/lib/modules/{}".format(to_text(
        subprocess.run(["uname", "-r"], capture_output=True, check=False).stdout).strip())

    booted_kernel_packages = []
    old_kernel_packages = []
    if params['lookup_packages']:
        dpkg_env = dict(os.environ)
        dpkg_env["LC_ALL"] = "C"
        for kernel in kernels:
            # Identify the currently booted kernel and unused old kernels by
            # querying which packages own directories in /lib/modules
            try:
                sp = subprocess.run(
                    ["dpkg-query", "-S", kernel],
                    check=True, capture_output=True, env=dpkg_env)
            except subprocess.CalledProcessError as e:
                # Ignore errors about directories not associated with a package
                if e.stderr.startswith(b"dpkg-query: no path found matching"):
                    continue
                raise e
            pkgs = []
            for line in to_text(sp.stdout).splitlines():
                if ":" in line:
                    pkgs.extend(pkg.strip() for pkg in line.split(":", 1)[0].split(",") if pkg.strip())
            if kernel.split("/")[-1] == booted_kernel.split("/")[-1]:
                booted_kernel_packages.extend(pkgs)
            elif kernel != latest_kernel:
                old_kernel_packages.extend(pkgs)

    # returns True if we're not booted into the latest kernel
    new_kernel_exists = bool(latest_kernel) and booted_kernel.split("/")[-1] != latest_kernel.split("/")[-1]
    module.exit_json(
        changed=False,
        new_kernel_exists=new_kernel_exists,
        old_packages=sorted(set(old_kernel_packages)),
        booted_packages=sorted(set(booted_kernel_packages))
    )


if __name__ == '__main__':
    main()
