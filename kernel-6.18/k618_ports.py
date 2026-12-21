#!/usr/bin/env python3
"""Apply required ACK 6.18 boot-adaptation edits to <common> (idempotent)."""

import os
import sys

CHANGES = []


def change(name, edits):
    CHANGES.append((name, edits))


# Unpack the built-in module-layer initramfs after the bootloader-provided ramdisks
# (vendor_boot, init_boot, or recovery) so our 6.18 modules and load lists override stock 5.15 ones
# without replacing device-specific init or fstab.
change("initramfs_last", [
    ("init/initramfs.c", """static void __init do_populate_rootfs(void *unused, async_cookie_t cookie)
{
\t/* Load the built in initramfs */
\tchar *err = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\tif (err)
\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */

\tif (!initrd_start || IS_ENABLED(CONFIG_INITRAMFS_FORCE))
\t\tgoto done;
""",
     """static void __init do_populate_rootfs(void *unused, async_cookie_t cookie)
{
\tchar *err;

\t/*
\t * k618 initramfs_last: the built-in initramfs goes on after the ramdisk the bootloader passes
\t * (the device's own vendor_boot and init_boot: its fstab, its init, its recovery), so that
\t * what it carries -- our modules and their lists -- wins where both have a file. With no
\t * ramdisk passed, or with INITRAMFS_FORCE, it is the only one.
\t */
\tif (!initrd_start || IS_ENABLED(CONFIG_INITRAMFS_FORCE)) {
\t\terr = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\t\tif (err)
\t\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */
\t\tgoto done;
\t}
""", 1),
    ("init/initramfs.c", """\t\tprintk(KERN_EMERG "Initramfs unpacking failed: %s\\n", err);
#endif
\t}

done:
""",
     """\t\tprintk(KERN_EMERG "Initramfs unpacking failed: %s\\n", err);
#endif
\t}

\t/* k618 initramfs_last: and the built-in one over it */
\terr = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\tif (err)
\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */

done:
""", 1),
])


def apply_change(root, name, edits):
    files = {}
    for rel, _, _, _ in edits:
        if rel not in files:
            p = os.path.join(root, rel)
            if not os.path.exists(p):
                sys.exit(f"k618_ports: {name}: missing {p}")
            files[rel] = open(p, encoding="utf-8").read()
    have = [new in files[rel] for rel, _, new, _ in edits]
    if all(have):
        return "already applied"
    if any(have):
        sys.exit(f"k618_ports: {name}: half-applied ({sum(have)}/{len(have)})")
    for rel, old, new, n in edits:
        found = files[rel].count(old)
        if found != n:
            sys.exit(f"k618_ports: {name}: {rel}: anchor found {found} times, expected {n}")
        files[rel] = files[rel].replace(old, new)
    for rel, text in files.items():
        open(os.path.join(root, rel), "w", encoding="utf-8", newline="").write(text)
    return f"applied ({len(edits)} edits)"


def main(argv):
    if len(argv) != 2:
        sys.exit("usage: k618_ports.py <common-dir>")
    root = argv[1].rstrip("/")
    for name, edits in CHANGES:
        print(f"k618_ports: {name}: {apply_change(root, name, edits)}")


if __name__ == "__main__":
    main(sys.argv)
