"""Optional PC test of the packaged ARM ELF with synthetic libc and no hardware."""
from pathlib import Path
import struct
import unittest

try:
    from elftools.elf.elffile import ELFFile
    import unicorn as uc
    from unicorn import arm_const as arm
except ImportError:
    uc = None


@unittest.skipUnless(uc, "PC test requires unicorn and pyelftools")
class ArmAdapter(unittest.TestCase):
    def test_capture_abi(self):
        # Exercise the actual adapter instruction stream. Resolve only the
        # imports used by its constructor and by cam_app's observed call set.
        vm = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        vm.mem_map(0, 0x100000)
        vm.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xf00000)
        vm.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        pack = lambda *args: struct.pack("<%dI" % len(args), *args)
        callbacks = {}
        requests = []

        def emulate(vm, address, size, data):
            name = callbacks[address]
            a, b, c = [vm.reg_read(r) for r in (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1,
                                               arm.UC_ARM_REG_R2)]
            result = 0
            if name == "getenv":
                result = 0x50000 if bytes(vm.mem_read(a, 11)) == b"K2_FRAME_FD" else 0x50010
            elif name == "strtol":
                result = 3 if a == 0x50000 else 4
            elif name == "__fxstat":
                # The archived ARM glibc rejects v0. Only v3 supplies this
                # struct layout, both at startup and on the reopened file.
                self.assertEqual(a, 3, "K2 ARM stat ABI mismatch")
                vm.mem_write(c, pack(1, 0, 0, b != 9, 0o100600, 1, 0, 0, 0, 0, 0, 3*1024**2))
            elif name == "send":
                requests.append(struct.unpack("<I", vm.mem_read(b, 4))[0])
                result = 4
            elif name == "recv":
                vm.mem_write(b, pack(1234))
                result = 4
            elif name == "clock_gettime":
                vm.mem_write(b, pack(30, 456000))
            elif name == "syscall":
                result = 777
            elif name == "__errno_location":
                result = 0x60000
            elif name not in ("fcntl", "unsetenv"):
                self.fail("Unexpected libc call " + name)
            vm.reg_write(arm.UC_ARM_REG_R0, result)
            vm.reg_write(arm.UC_ARM_REG_PC, vm.reg_read(arm.UC_ARM_REG_LR))

        with Path(__file__).with_name("capture.so").open("rb") as lib:
            elf = ELFFile(lib)
            for section in elf.iter_segments():
                if section["p_type"] == "PT_LOAD":
                    vm.mem_write(section["p_vaddr"], section.data())
            symbols = elf.get_section_by_name(".dynsym")
            for entry in elf.get_section_by_name(".rel.plt").iter_relocations():
                idx = entry["r_info_sym"]
                dest = 0x80000 + 4*idx
                callbacks[dest] = symbols.get_symbol(idx).name
                vm.mem_write(entry["r_offset"], pack(dest))
            init, = struct.unpack("<I", elf.get_section_by_name(".init_array").data())
            ioctl = symbols.get_symbol_by_name("ioctl")[0]["st_value"]
        vm.hook_add(uc.UC_HOOK_CODE, emulate, begin=0x80000, end=0x80fff)

        def call(address, *args):
            vm.reg_write(arm.UC_ARM_REG_SP, 0xe0000)
            vm.reg_write(arm.UC_ARM_REG_LR, 0xf0000)
            for i, value in enumerate(args):
                vm.reg_write(arm.UC_ARM_REG_R0+i, value)
            vm.emu_start(address, 0xf0000, count=5000)
            self.assertEqual(vm.reg_read(arm.UC_ARM_REG_PC), 0xf0000)
            return vm.reg_read(arm.UC_ARM_REG_R0)

        def request(code, data, result=0, fd=5):
            vm.mem_write(0x70000, pack(*data).ljust(204, b"\0"))
            self.assertEqual(call(ioctl, fd, code, 0x70000), result)
            return struct.unpack("<17I", vm.mem_read(0x70000, 68))

        call(init)
        fmt = [1, 1920, 1080, 0x34363248]
        request(0xc0cc5605, fmt, 777, fd=9)
        request(0xc0cc5605, fmt)
        request(0xc0cc5616, [1])
        self.assertEqual(request(0xc0cc5615, [1])[3:5], (1, 15))
        request(0xc0145608, [3, 1, 1])
        for i in range(3):
            buf = [i, 1]+[0]*10+[1]
            self.assertEqual(request(0xc0445609, buf)[13:15], (i*1024**2, 1024**2))
            request(0xc044560f, buf)
        request(0x40045612, [1])
        for i in range(30):
            buf = request(0xc0445611, [1])
            self.assertEqual((buf[0], buf[2], buf[5], buf[6], buf[11]), (i%3, 1234, 30, 456, i))
            request(0xc044560f, buf)
        self.assertEqual(requests, [0, 1, 2]*10)
        request(0x40045613, [1])
        request(0xc0445611, [1], 0xffffffff)
