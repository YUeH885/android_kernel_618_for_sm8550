"""Validate a rebuilt v4 boot image, exact AK3 payload and all module CRCs."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import zipfile


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def elf64_section_names(data):
    check(len(data) >= 64 and data[:5] == b'\x7fELF\x02', 'Invalid ELF64 object')
    e_shoff = struct.unpack_from('<Q', data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', data, 58)
    check(e_shoff and e_shnum and e_shstrndx < e_shnum, 'Missing ELF64 section header table')
    str_off = e_shoff + e_shstrndx * e_shentsize
    shstr_offset, shstr_size = struct.unpack_from('<QQ', data, str_off + 24)
    shstrtab = data[shstr_offset:shstr_offset + shstr_size]
    names = set()
    for i in range(e_shnum):
        sh_name = struct.unpack_from('<I', data, e_shoff + i * e_shentsize)[0]
        if sh_name < len(shstrtab):
            end = shstrtab.find(b'\0', sh_name)
            names.add(shstrtab[sh_name:end if end != -1 else len(shstrtab)].decode('latin1'))
    return names


def cpio_files(data):
    files = {}
    pos = 0
    while pos < len(data):
        while pos < len(data) and data[pos] == 0:
            pos += 1
        if pos == len(data):
            break
        check(data[pos:pos + 6] in (b'070701', b'070702'), f'Invalid cpio header at {pos}')
        fields = [int(data[pos + 6 + 8 * i:pos + 14 + 8 * i], 16) for i in range(13)]
        size, namesize = fields[6], fields[11]
        name = data[pos + 110:pos + 110 + namesize - 1].decode('utf-8')
        start = (pos + 110 + namesize + 3) & ~3
        end = start + size
        check(end <= len(data), f'Truncated cpio member: {name}')
        if name != 'TRAILER!!!':
            files[name.removeprefix('./')] = data[start:end]
        pos = (end + 3) & ~3
    return files


def main():
    dist = Path(sys.argv[1]).resolve()
    project = Path(__file__).resolve().parents[1]
    build = Path(os.environ['K618'])
    image = (dist / 'boot.img').read_bytes()
    check(image[:8] == b'ANDROID!', 'Not an Android boot image')
    kernel_size, ramdisk_size = struct.unpack_from('<II', image, 8)
    version = struct.unpack_from('<I', image, 40)[0]
    check(version == 4, f'Expected boot header v4, got v{version}')
    kernel = image[4096:4096 + kernel_size]
    rdstart = 4096 + ((kernel_size + 4095) & ~4095)
    ramdisk = image[rdstart:rdstart + ramdisk_size]
    cmdline = image[44:1580].split(b'\0', 1)[0].decode()
    check(len(kernel) == kernel_size and len(ramdisk) == ramdisk_size, 'Truncated boot image')
    check(ramdisk_size == 0, f'Expected v4 boot image with ramdisk_size=0 (embedded in Image), got {ramdisk_size}')
    ir_image = build / 'out-gki-ir/arch/arm64/boot/Image'
    check(ir_image.is_file() and ir_image.read_bytes() == kernel,
          'boot.img kernel differs from out-gki-ir/arch/arm64/boot/Image')
    with zipfile.ZipFile(dist / 'nuwa-kernel-6.18-AnyKernel3.zip') as archive:
        check(archive.testzip() is None, 'AK3 zip CRC failure')
        check(archive.read('Image') == kernel, 'AK3 kernel differs from boot.img')
        check('ramdisk-new.cpio.lz4' not in archive.namelist(),
              'AK3 zip still carries a redundant ramdisk-new.cpio.lz4')
        check(archive.read('anykernel.sh') == (project / 'tools/ak3/anykernel-618.sh').read_bytes(), 'AK3 installer differs')
    # The kernel carries the module layer (CONFIG_INITRAMFS_SOURCE) and unpacks it after the
    # bootloader's ramdisks; INITRAMFS_FORCE would drop the device's own ramdisks.
    embedded = build / 'boot-test/initramfs.cpio'
    staged_cpio = build / 'boot-test/stage/overlay.cpio'
    check(embedded.is_file() and staged_cpio.is_file(), 'Missing embedded/staged initramfs.cpio')
    raw = embedded.read_bytes()
    check(raw == staged_cpio.read_bytes(), 'Built-in initramfs.cpio differs from staged overlay.cpio')
    files = cpio_files(raw)
    for name in ('k618_umh', 'lib/modules/modules.load', 'lib/modules/modules.load.recovery',
                 'lib/modules/modules.load.charger', 'lib/modules/k618_batch.load'):
        check(name in files, f'Embedded initramfs is missing {name}')
    foreign = sorted(n for n in files if n not in ('k618_umh', 'lib') and not n.startswith('lib/'))
    check(not foreign, 'Embedded initramfs carries more than the module layer: ' + ', '.join(foreign[:10]))
    ir_config = (build / 'out-gki-ir/.config').read_text().splitlines()
    check(any(line.startswith('CONFIG_INITRAMFS_SOURCE=') and line.endswith('/initramfs.cpio"')
              for line in ir_config), 'Embedded-initramfs kernel has no module-layer source')
    check('CONFIG_INITRAMFS_FORCE=y' not in ir_config, 'INITRAMFS_FORCE is enabled')
    umh = files['k618_umh']
    check(len(umh) >= 64 and umh[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', umh, 18)[0] == 183,
          'k618_umh is not a valid AArch64 ELF binary')
    modules = {Path(n).name: value for n, value in files.items() if n.startswith('lib/modules/') and n.endswith('.ko')}
    # Verify relinked vmlinux did not leave stripped-away invalid .BTF sections in any embedded module.
    btf_modules = sorted(name for name, blob in modules.items() if '.BTF' in elf64_section_names(blob))
    check(not btf_modules, 'Embedded modules still contain unused .BTF section: ' + ', '.join(btf_modules[:10]))
    for listing in ('modules.load', 'k618_batch.load'):
        for name in files['lib/modules/' + listing].decode().splitlines():
            check(name in modules, f'{listing} names missing module {name}')
    core_modules = [
        'msm_drm.ko', 'msm_kgsl.ko', 'kiwi_v2.ko', 'camera.ko',
        'fts_touch_spi.ko', 'xiaomi_touch.ko', 'cs35l41_dlkm.ko',
        'frpc-adsprpc.ko', 'qti_battery_charger.ko', 'qcom-hv-haptics.ko',
        'ufs-qcom.ko', 'k618_load.ko', 'k618_insmod.ko', 'k618_mi_thermal.ko',
    ]
    missing_core = [m for m in core_modules if m not in modules]
    check(not missing_core, 'Core hardware/project modules missing: ' + ', '.join(missing_core))
    mod_opts = files['lib/modules/modules.options'].decode()
    check('options k618_load ' in mod_opts and 'options k618_insmod ' in mod_opts,
          'modules.options is missing k618_load or k618_insmod options')
    check('mibbr.ko' in modules and
          'mibbr.ko' in files['lib/modules/k618_batch.load'].decode().splitlines(),
          'Official TCP policy module missing from the load list')
    check(files['lib/modules/modules.load.recovery'] == files['lib/modules/modules.load'] ==
          files['lib/modules/modules.load.charger'], 'Recovery/charger first-stage lists differ')
    # Drivers for hardware of the 13 and 13 Ultra (k618_timg.sh DEVICES=1): batch only.
    batch_list = files['lib/modules/k618_batch.load'].decode().splitlines()
    device_modules = ['qcom-i2c-pmic.ko', 'qcom_pm8008-regulator.ko', 'stmvl53l5.ko']
    missing_devices = [m for m in device_modules if m not in modules or m not in batch_list]
    check(not missing_devices, 'Device driver modules missing from the batch: ' + ', '.join(missing_devices))
    # Modules built from the project's sources into the batch (k618_timg.sh MIPOWER=1, PERFMGR=1).
    project_modules = ['mi_power.ko', 'k618_mi_shim.ko', 'perfmgr.ko']
    missing_project = [m for m in project_modules if m not in modules or m not in batch_list]
    check(not missing_project, 'Project modules missing from the batch: ' + ', '.join(missing_project))
    walt_modules = ['rtg.ko', 'sched-walt.ko', 'mi_game.ko']
    missing_walt = [m for m in walt_modules if m not in modules or m not in batch_list]
    check(not missing_walt, 'WALT modules missing from the batch: ' + ', '.join(missing_walt))
    check('plat_common.ko' in modules, 'plat_common.ko missing from embedded initramfs')
    patcher_spec = importlib.util.spec_from_file_location(
        'k618_patch_plat_common', project / 'kernel-6.18/k618_patch_plat_common.py')
    patcher_mod = importlib.util.module_from_spec(patcher_spec)
    patcher_spec.loader.exec_module(patcher_mod)
    check(patcher_mod.is_plat_fastpath_fixed(modules['plat_common.ko']),
          'plat_common.ko plat_game_choose_cpu_fastpath() NULL fallback still returns 0 instead of -1')
    check('walt_compat=1' not in files['lib/modules/modules.options'].decode(),
          'walt_compat=1 must be disabled when sched-walt.ko is staged')
    # Use the original port's ELF decoder, but enforce failure instead of merely reporting.
    decoder_path = project / 'kernel-6.18/k618_kmi_check.py'
    namespace = {'__name__': 'kmi_decoder'}
    source = decoder_path.read_text(encoding='utf-8')
    exec(compile(source.rsplit('\nmain()', 1)[0], str(decoder_path), 'exec'), namespace)
    core_lines = []
    symbols = {}
    for line in (build / 'out-gki/Module.symvers').read_text().splitlines():
        fields = line.split('\t')
        if len(fields) >= 3 and fields[2] == 'vmlinux':
            core_lines.append(line)
            symbols[fields[1]] = int(fields[0], 16)
    # Other rows describe GKI modules, some of which this device replaces with vendor
    # implementations. Only vmlinux is always present; depmod reads the actual staged
    # providers for everything else, including the vendor QMI implementation.
    kernel_symvers = dist / 'kernel.symvers'
    kernel_symvers.write_text('\n'.join(core_lines) + '\n', encoding='utf-8')
    # Inspect the actual installed module set: superseded build-tree Module.symvers files
    # are not authoritative when a device-specific implementation replaces a techpack.
    depmod = (build / 'boot-test/depmod.err').read_text(errors='replace')
    errors = [line for line in depmod.splitlines()
              if 'unknown symbol' in line.lower() or 'disagrees about version' in line.lower()]
    check(not errors, 'depmod reported unresolved/versioned symbols:\n' + '\n'.join(errors[:30]))
    release = (build / 'out-gki/include/config/kernel.release').read_text().strip()
    version_check = subprocess.run(
        ['depmod', '-n', '-e', '-E', str(kernel_symvers),
         '-b', str(build / 'boot-test/stage/mods'), release],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    check(version_check.returncode == 0, 'depmod version check failed: ' + version_check.stderr)
    version_errors = [line for line in version_check.stderr.splitlines()
                      if 'unknown symbol' in line.lower() or 'version' in line.lower() and 'disagree' in line.lower()]
    check(not version_errors, 'depmod CRC check failed:\n' + '\n'.join(version_errors[:30]))
    crc_mismatches = []
    imports_checked = 0
    for path in (build / 'boot-test/stage/rd/lib/modules').glob('*.ko'):
        for name, crc in (namespace['versions'](path) or {}).items():
            if name in symbols:
                imports_checked += 1
                if symbols[name] != crc:
                    crc_mismatches.append(f'{path.name}: {name}')
    check(not crc_mismatches, 'KMI CRC mismatch: ' + ', '.join(crc_mismatches[:30]))
    check(imports_checked > 0, 'No versioned imports were inspected')
    # Every versioned import of every staged module against its provider: another staged module
    # (its __crc_* symbols) or vmlinux -- the check k618_timg.sh runs before it builds the image.
    stage_crc = subprocess.run(
        [sys.executable, '-I', str(project / 'kernel-6.18/k618_stage_crc.py'),
         str(build / 'out-gki/Module.symvers'), str(build / 'boot-test/stage/rd/lib/modules')],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    summary = re.search(r'k618_stage_crc: (\d+) modules, (\d+) versioned imports checked, (\d+) differ, '
                        r'(\d+) with no provider here', stage_crc.stdout)
    check(summary is not None, 'Module import check gave no summary:\n' + stage_crc.stdout[-2000:])
    check(stage_crc.returncode == 0 and summary[3] == '0' and summary[4] == '0',
          'Module import CRC mismatch or missing provider:\n' + stage_crc.stdout[-3000:])
    check(int(summary[2]) > imports_checked, 'Module-to-module imports were not inspected')
    stage_imports = {'modules': int(summary[1]), 'versioned_imports_checked': int(summary[2]),
                     'mismatches': 0, 'without_staged_provider': int(summary[4]),
                     'providers': 'staged modules and vmlinux'}
    config = (build / 'out-gki/.config').read_text()
    config_lines = config.splitlines()
    for option in ('CONFIG_KSU=y',
                   'CONFIG_STATIC_USERMODEHELPER=y',
                   'CONFIG_STATIC_USERMODEHELPER_PATH="/k618_umh"',
                   'CONFIG_MEMCOMP=y', 'CONFIG_ZSMALLOC=y',
                   '# CONFIG_ZRAM is not set', '# CONFIG_ZSWAP is not set',
                   'CONFIG_TCP_CONG_BBR=y', 'CONFIG_TCP_CONG_CUBIC=y',
                   'CONFIG_NET_SCH_FQ=y', 'CONFIG_NET_SCH_FQ_CODEL=y',
                   'CONFIG_DEFAULT_TCP_CONG="cubic"'):
        check(option in config_lines, f'Missing kernel option {option}')
    check('CONFIG_KSU_SUSFS=y' not in config_lines, 'Unexpected CONFIG_KSU_SUSFS=y in official KernelSU build')
    cmdline_items = cmdline.split()
    expected_splash = 'msm_drm.k618_cont_splash=0' if os.environ.get('CONT_SPLASH') == '0' else 'msm_drm.k618_cont_splash=1'
    for argument in ('log_buf_len=2M',
                     'sysctl.kernel.printk=1',
                     'panic=5',
                     expected_splash,
                     'sysctl.kernel.sched_util_clamp_min_rt_default=0',
                     'android_arch_task_struct_size=1024',
                     'sched_proxy_exec=0',
                     'erofs.reserved_pages=64',
                     'restrict_cma_redirect=false'):
        check(argument in cmdline_items, f'Missing boot argument {argument}')
    check('kernelsu.allow_shell=1' not in cmdline_items,
          'Unexpected debug argument kernelsu.allow_shell=1 in release cmdline')
    check('sysctl.kernel.panic_on_oops=0' not in cmdline_items,
          'Unexpected debug argument sysctl.kernel.panic_on_oops=0 in release cmdline')
    check('printk.devkmsg=on' not in cmdline_items,
          'Unexpected debug argument printk.devkmsg=on in release cmdline')
    check('initcall_blacklist=qcom_geni_serial_init' not in cmdline_items,
          'initcall_blacklist=qcom_geni_serial_init blocks GCC/NOC sync_state')
    source = build / 'ws/common'
    feature_checks = {
        'initramfs_last': 'k618 initramfs_last' in (source/'init/initramfs.c').read_text(),
        'walt_schedutil_compat': 'k618: "walt" maps to schedutil' in (source/'drivers/cpufreq/cpufreq.c').read_text(),
        'walt_epss_dt': 'k618 walt_epss_dt' in (source/'drivers/of/base.c').read_text(),
        'qcom_geni_con_enabled': 'k618 qcom_geni_con_enabled' in (source/'drivers/tty/serial/qcom_geni_serial.c').read_text(),
        'gdsc_hw_ctrl_disable': 'k618: allow gdsc_disable under HW_CONTROL_MASK' in (build/'soc/drivers/clk/qcom/gdsc-regulator.c').read_text(),
        'parallel_dag_loader': 'parallel DAG (' in (project/'kernel-6.18/k618_load.c').read_text(),
        'zstd_repeat_tail': (
            'if (diff == 1) { ZSTD_memset(op, *ip, length); return; }'
            in ' '.join((source/'lib/zstd/decompress/zstd_decompress_block.c').read_text().split())
        ),
        'zstd_page_fast': 'ZSTD_PAGE_LEVEL' in (source/'crypto/zstd.c').read_text(),
    }
    patches = project / 'patches'
    series = [
        line.strip()
        for line in (patches / 'gki-6.18.series').read_text().splitlines()
        if line.strip() and not line.lstrip().startswith('#')
    ]
    check(series, 'Empty GKI patch series')
    for name in series:
        patch = patches / f'{name}-6.18.patch'
        feature_checks[name.replace('-', '_')] = (
            patch.is_file() and
            subprocess.run(
                ['git', 'apply', '--reverse', '--check', str(patch)],
                cwd=source, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode == 0
        )
    check(all(feature_checks.values()), 'Missing configured source feature: ' + str(feature_checks))
    report = {
        'status': 'passed', 'kernel_release': release, 'boot_header': version,
        'kernel_bytes': kernel_size, 'ramdisk_bytes': ramdisk_size,
        'embedded_initramfs_bytes': len(raw),
        'module_count': len(modules), 'versioned_imports_checked': imports_checked,
        'module_imports': stage_imports,
        'crc_mismatches': crc_mismatches, 'depmod_symbol_errors': errors,
        'depmod_version_errors': version_errors,
        'kernel_sha256': hashlib.sha256(kernel).hexdigest(),
        'embedded_initramfs_sha256': hashlib.sha256(raw).hexdigest(), 'cmdline': cmdline,
        'configured_source_features': feature_checks,
        'ramdisk': {'content': 'embedded module layer only (lib/, k618_umh); boot ramdisk omitted',
                    'entries': len(files), 'embedded_copy_identical': True,
                    'device_modules': device_modules, 'project_modules': project_modules},
        'tcp': {'built_in_congestion_control': ['cubic', 'bbr'], 'default': 'cubic',
                'built_in_qdiscs': ['fq', 'fq_codel'], 'vendor_policy_module': 'mibbr.ko'},
        'limits': 'Build, payload and static ABI validation; hardware behavior requires device testing.'
    }
    (dist / 'validation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
