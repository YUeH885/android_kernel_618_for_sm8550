#!/usr/bin/env python3
"""Fix madrid plat_common.ko's plat_game_choose_cpu_fastpath() NULL-hook bug.

On Xiaomi 18 Pro Max (madrid), mi_game.ko registers hook slot 20 so
plat_game_choose_cpu_fastpath() returns -1 for non-game tasks. On SM8550,
mi_game.ko cannot be loaded (depends on madrid-only mist.ko), so every CFS
wakeup hits the NULL-hook fallback in plat_common.ko. Unlike sibling selectors
(plat_game_choose_cpu, plat_game_choose_exclusive_cpus,
plat_find_idle_cpu_in_freq_domain) which return -1, plat_game_choose_cpu_fastpath
returns 0 (CPU 0), forcing sched-walt.ko to take fastpath=5 with candidates=0x1
on every wakeup. Patch the NULL-hook return instruction from `mov w0, wzr` to
`mov w0, #-1`.
"""
import argparse
from pathlib import Path
import struct
import sys

ELF_MAGIC = b'\x7fELF'
ELFCLASS64 = 2
ELFDATA2LSB = 1
EM_AARCH64 = 183
SHT_SYMTAB = 2
SHT_RELA = 4

TARGET_SYMBOL = 'plat_game_choose_cpu_fastpath'
INSN_MOV_W0_WZR = 0x2a1f03e0
INSN_MOV_W0_NEG1 = 0x12800000
INSN_RET = 0xd65f03c0


def _cstr(blob: bytes, offset: int) -> str:
    end = blob.find(b'\0', offset)
    if end < 0:
        end = len(blob)
    return blob[offset:end].decode('utf-8', errors='replace')


def locate_null_fallback(data: bytes) -> tuple[int, int]:
    """Return (file_offset, instruction) of the NULL-hook return in plat_common.ko."""
    if len(data) < 64 or data[:4] != ELF_MAGIC:
        raise ValueError('not an ELF file')
    if data[4] != ELFCLASS64 or data[5] != ELFDATA2LSB:
        raise ValueError('expected 64-bit little-endian ELF')
    e_machine = struct.unpack_from('<H', data, 18)[0]
    if e_machine != EM_AARCH64:
        raise ValueError(f'expected EM_AARCH64 ({EM_AARCH64}), got {e_machine}')

    e_shoff = struct.unpack_from('<Q', data, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from('<HH', data, 58)
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sections.append(struct.unpack_from('<IIQQQQIIQQ', data, off))

    symtab = None
    for sec in sections:
        if sec[1] == SHT_SYMTAB:
            symtab = sec
            break
    if symtab is None:
        raise ValueError('missing SHT_SYMTAB')

    strtab = sections[symtab[6]]
    strbytes = data[strtab[4]:strtab[4] + strtab[5]]
    entsize = symtab[9] or 24
    sym_shndx = sym_val = sym_size = None
    for pos in range(symtab[4], symtab[4] + symtab[5], entsize):
        st_name, _info, _other, st_shndx, st_value, st_size = struct.unpack_from('<IBBHQQ', data, pos)
        if _cstr(strbytes, st_name) == TARGET_SYMBOL:
            sym_shndx, sym_val, sym_size = st_shndx, st_value, st_size
            break
    if sym_shndx is None:
        raise ValueError(f'symbol {TARGET_SYMBOL} not found')
    if sym_shndx >= len(sections) or sym_size < 16 or (sym_size % 4) != 0:
        raise ValueError(f'unexpected {TARGET_SYMBOL} section={sym_shndx} size={sym_size}')

    text_sec = sections[sym_shndx]
    fn_file_off = text_sec[4] + sym_val
    n_insns = sym_size // 4
    insns = struct.unpack_from(f'<{n_insns}I', data, fn_file_off)

    cbz_hits = [i for i, insn in enumerate(insns) if (insn & 0xff000000) == 0xb4000000]
    if len(cbz_hits) != 1:
        raise ValueError(f'expected 1 cbz in {TARGET_SYMBOL}, found {len(cbz_hits)}')

    cbz_idx = cbz_hits[0]
    imm19 = (insns[cbz_idx] >> 5) & 0x7ffff
    if imm19 & 0x40000:
        imm19 -= 0x80000
    target_idx = cbz_idx + imm19
    if target_idx < 0 or target_idx + 1 >= n_insns:
        raise ValueError(f'cbz target {target_idx} out of {TARGET_SYMBOL} bounds ({n_insns})')
    if insns[target_idx + 1] != INSN_RET:
        raise ValueError(
            f'expected ret (0x{INSN_RET:08x}) after fallback at +{target_idx * 4:#x}, '
            f'got 0x{insns[target_idx + 1]:08x}')

    target_sec_off = sym_val + target_idx * 4
    for sec in sections:
        if sec[1] == SHT_RELA and sec[7] == sym_shndx:
            rela_ent = sec[9] or 24
            for pos in range(sec[4], sec[4] + sec[5], rela_ent):
                r_offset = struct.unpack_from('<Q', data, pos)[0]
                if r_offset == target_sec_off:
                    raise ValueError(f'unexpected relocation at {TARGET_SYMBOL} fallback offset {target_sec_off:#x}')

    return fn_file_off + target_idx * 4, insns[target_idx]


def is_plat_fastpath_fixed(data: bytes) -> bool:
    """Return True if plat_game_choose_cpu_fastpath NULL fallback returns -1."""
    _off, insn = locate_null_fallback(data)
    if insn == INSN_MOV_W0_NEG1:
        return True
    if insn == INSN_MOV_W0_WZR:
        return False
    raise ValueError(f'unexpected fallback instruction 0x{insn:08x} in {TARGET_SYMBOL}')


def patch_file(path: Path, check_only: bool) -> int:
    raw = bytearray(path.read_bytes())
    off, insn = locate_null_fallback(raw)
    if insn == INSN_MOV_W0_NEG1:
        print(f'k618_patch_plat_common: {path.name} already fixed (mov w0, #-1 at {off:#x})')
        return 0
    if insn != INSN_MOV_W0_WZR:
        print(f'k618_patch_plat_common: unexpected instruction {insn:#010x} at {off:#x}', file=sys.stderr)
        return 1
    if check_only:
        print(f'k618_patch_plat_common: {path.name} still returns 0 (mov w0, wzr) at {off:#x}', file=sys.stderr)
        return 1
    struct.pack_into('<I', raw, off, INSN_MOV_W0_NEG1)
    path.write_bytes(raw)
    print(f'k618_patch_plat_common: patched {TARGET_SYMBOL} NULL fallback (0 -> -1) at {off:#x}')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true', help='Verify without modifying the file')
    parser.add_argument('module', type=Path, help='Path to staged plat_common.ko')
    args = parser.parse_args()
    try:
        return patch_file(args.module, args.check)
    except ValueError as exc:
        print(f'k618_patch_plat_common: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
