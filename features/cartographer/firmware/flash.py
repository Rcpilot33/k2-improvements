#!/usr/bin/env python3
"""
On-device Cartographer Firmware Flasher for K2.
Supports: STM32G431 (V4), STM32F042 (V3/Survey)


Protocol based on Katapult flashtool.py by Eric Callahan
"""
from __future__ import annotations
print("Loading...", flush=True)

import sys
import os
import struct

import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import time
import urllib.request
from typing import Optional, Union

# ============================================================================
# Add bundled deps to path (must be before importing rich/usb)
# ============================================================================
_script_dir = os.path.dirname(os.path.abspath(__file__))
_deps_dir = os.path.join(_script_dir, 'deps')
if os.path.isdir(_deps_dir):
    sys.path.insert(0, _deps_dir)

# ============================================================================
# Rich UI Setup
# ============================================================================
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeRemainingColumn
from rich.prompt import Prompt
from rich import box
from rich.live import Live
from rich.text import Text

console = Console()

# ============================================================================
# USB support via pyusb
# ============================================================================
def _import_usb():
    """Import usb modules and configure backend."""
    import usb.core
    import usb.util
    import usb.backend.libusb1
    import ctypes
    
    # OpenWrt needs explicit backend loading
    try:
        ctypes.CDLL('/usr/lib/libusb-1.0.so.0', mode=ctypes.RTLD_GLOBAL)
        _backend = usb.backend.libusb1.get_backend(find_library=lambda x: '/usr/lib/libusb-1.0.so.0')
        _orig_find = usb.core.find
        usb.core.find = lambda *args, **kwargs: _orig_find(*args, backend=_backend, **kwargs) if 'backend' not in kwargs else _orig_find(*args, **kwargs)
    except:
        pass

try:
    _import_usb()
    import usb.core
    import usb.util
    HAS_USB = True
except ModuleNotFoundError:
    console.print("[red]ERROR:[/red] pyusb not found in deps/ folder")
    console.print("Make sure deps/ folder contains usb package")
    sys.exit(1)

def crc16_ccitt(buf: Union[bytes, bytearray]) -> int:
    crc = 0xffff
    for data in buf:
        data ^= crc & 0xff
        data ^= (data & 0x0f) << 4
        crc = ((data << 8) | (crc >> 8)) ^ (data >> 4) ^ (data << 3)
    return crc & 0xFFFF



# Katapult Defs
CMD_HEADER = b'\x01\x88'
CMD_TRAILER = b'\x99\x03'
BOOTLOADER_CMDS = {
    'CONNECT': 0x11,
    'SEND_BLOCK': 0x12,
    'SEND_EOF': 0x13,
    'REQUEST_BLOCK': 0x14,
    'COMPLETE': 0x15,
}

ACK_SUCCESS = 0xa0
ACK_ERROR = 0xf2
ACK_BUSY = 0xf3

# USB IDs
KLIPPER_VID = 0x1d50
KLIPPER_PID = 0x614e
KATAPULT_VID = 0x1d50
KATAPULT_PID = 0x6177

# CDC-ACM control requests
SET_LINE_CODING = 0x20
SET_CONTROL_LINE_STATE = 0x22

class FlashError(Exception):
    pass

# ============================================================================
# Service Management (stop Klipper access to USB device)
# ============================================================================

# Track if cartographer service exists
_cartographer_service_exists = None

def stop_services():
    """Stop services that might hold the USB device."""
    global _cartographer_service_exists
    
    try:
        result = subprocess.run(["/etc/init.d/cartographer", "stop"], 
                                capture_output=True, timeout=10)
        _cartographer_service_exists = True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        _cartographer_service_exists = False
    
    try:
        subprocess.run(["killall", "usb_bridge_new"], capture_output=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    
    time.sleep(0.5)

def start_services():
    """Restart cartographer service if it exists."""
    global _cartographer_service_exists
    
    if _cartographer_service_exists:
        try:
            subprocess.run(["/etc/init.d/cartographer", "start"], 
                          capture_output=True, timeout=10)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

def device_present(vid: int, pid: int):
    """Check if USB device with given VID:PID is present."""
    return usb.core.find(idVendor=vid, idProduct=pid)

# ============================================================================
# Direct USB Communication
# ============================================================================

class USBDevice:
    """Direct USB CDC-ACM communication - no bridge needed."""
    
    def __init__(self, dev: usb.core.Device):
        self.dev = dev
        self.ep_in = None
        self.ep_out = None
        self.read_buffer = bytearray()
        
    def setup(self):
        """Claim interfaces and find endpoints."""
        for iface in [0, 1]:
            try:
                if self.dev.is_kernel_driver_active(iface):
                    self.dev.detach_kernel_driver(iface)
            except:
                pass
        
        try:
            self.dev.set_configuration()
        except usb.core.USBError:
            pass
        
        usb.util.claim_interface(self.dev, 0)
        usb.util.claim_interface(self.dev, 1)
        
        cfg = self.dev.get_active_configuration()
        intf = cfg[(1, 0)]
        
        self.ep_out = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
        )
        self.ep_in = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
        )
        
        if not self.ep_in or not self.ep_out:
            raise FlashError("Could not find USB endpoints")
        
        # Set line coding (250000 baud, 8N1)
        line_coding = struct.pack('<IBBB', 250000, 0, 0, 8)
        self.dev.ctrl_transfer(0x21, SET_LINE_CODING, 0, 0, line_coding)
        
        # Set control line state (DTR + RTS)
        self.dev.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, 0x0003, 0, None)
    
    def write(self, data: bytes) -> int:
        """Write data to USB device."""
        return self.ep_out.write(data, timeout=5000)
    
    def read(self, size: int = 64, timeout: int = 2000) -> bytes:
        """Read data from USB device."""
        try:
            data = self.ep_in.read(size, timeout=timeout)
            return bytes(data)
        except usb.core.USBTimeoutError:
            return b''
        except usb.core.USBError as e:
            if e.errno == 110:
                return b''
            raise
    
    def read_until(self, terminator: bytes, timeout: float = 2.0) -> bytes:
        """Read until terminator is found."""
        start = time.time()
        while time.time() - start < timeout:
            chunk = self.read(64, timeout=100)
            if chunk:
                self.read_buffer.extend(chunk)
            
            pos = self.read_buffer.find(terminator)
            if pos >= 0:
                result = bytes(self.read_buffer[:pos + len(terminator)])
                self.read_buffer = self.read_buffer[pos + len(terminator):]
                return result
        
        result = bytes(self.read_buffer)
        self.read_buffer.clear()
        return result
    
    def reset(self):
        """Reset USB state - flush buffers and reinitialize CDC-ACM."""
        try:
            self.read_buffer.clear()
            for _ in range(10):
                try:
                    self.ep_in.read(64, timeout=10)
                except:
                    break
            
            self.dev.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, 0x0000, 0, None)
            time.sleep(0.1)
            self.dev.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, 0x0003, 0, None)
            time.sleep(0.1)
        except:
            pass
    
    def hard_reset(self):
        """Do a USB device reset - forces re-enumeration."""
        try:
            self.dev.reset()
            time.sleep(0.5)
        except usb.core.USBError:
            pass
    
    def close(self):
        """Release USB interfaces."""
        try:
            usb.util.release_interface(self.dev, 0)
            usb.util.release_interface(self.dev, 1)
        except:
            pass

# ============================================================================
# Flasher
# ============================================================================

class DirectFlasher:
    def __init__(self, usb_dev: USBDevice, fw_path: Optional[pathlib.Path]):
        self.usb = usb_dev
        self.firmware_path = fw_path
        self.fw_sha = hashlib.sha1()
        self.primed = False
        self.file_size = 0
        self.block_size = 64
        self.block_count = 0
        self.app_start_addr = 0
        self.mcu_type = "unknown"

    def _build_command(self, cmd: int, payload: bytes = b'') -> bytes:
        word_cnt = (len(payload) // 4) & 0xFF
        out_cmd = bytearray(CMD_HEADER)
        out_cmd.append(cmd)
        out_cmd.append(word_cnt)
        if payload:
            out_cmd.extend(payload)
        crc = crc16_ccitt(out_cmd[2:])
        out_cmd.extend(struct.pack("<H", crc))
        out_cmd.extend(CMD_TRAILER)
        return bytes(out_cmd)

    def prime(self):
        """Prime double-buffered USB with invalid command."""
        msg = self._build_command(0x90, b"")
        self.usb.write(msg)
        self.primed = True
        time.sleep(0.2)
        self.usb.read(256, timeout=500)

    def send_command(self, cmdname: str, payload: bytes = b'', tries: int = 5, timeout: float = 2.0) -> bytearray:
        cmd = BOOTLOADER_CMDS[cmdname]
        out_cmd = self._build_command(cmd, payload)
        
        for attempt in range(tries):
            self.usb.read_buffer.clear()
            while self.usb.read(64, timeout=5):
                pass
            
            self.usb.write(out_cmd)
            
            data = bytearray()
            start = time.time()
            while time.time() - start < timeout:
                chunk = self.usb.read(64, timeout=200)
                if chunk:
                    data.extend(chunk)
                    
                    result = self._try_parse_response(data, cmd)
                    if result is not None:
                        time.sleep(0.002)
                        while self.usb.read(64, timeout=5):
                            pass
                        return result
                elif len(data) > 0:
                    time.sleep(0.05)
                    continue
            
            time.sleep(0.3)
        
        raise FlashError(f"Command {cmdname} failed after {tries} attempts")
    
    def _try_parse_response(self, data: bytearray, expected_cmd: int) -> Optional[bytearray]:
        """Try to parse a valid response for the expected command from data."""
        pos = 0
        while pos <= len(data) - 8:
            if data[pos:pos+2] != CMD_HEADER:
                pos += 1
                continue
            
            recd_ack = data[pos + 2]
            recd_len = data[pos + 3] * 4
            expected_size = 8 + recd_len
            
            if pos + expected_size > len(data):
                return None
            
            trailer = data[pos + expected_size - 2:pos + expected_size]
            if trailer != CMD_TRAILER:
                pos += 1
                continue
            
            recd_crc, = struct.unpack("<H", data[pos + expected_size - 4:pos + expected_size - 2])
            calc_crc = crc16_ccitt(data[pos + 2:pos + expected_size - 4])
            if recd_crc != calc_crc:
                pos += 1
                continue
            
            if self.primed and recd_ack == ACK_ERROR:
                self.primed = False
                pos += expected_size
                continue
            
            if recd_len >= 4:
                cmd_response, = struct.unpack("<I", data[pos + 4:pos + 8])
                if cmd_response != expected_cmd:
                    pos += expected_size
                    continue
            
            if recd_ack == ACK_BUSY:
                return None
            
            if recd_ack != ACK_SUCCESS:
                return None
            
            if recd_len <= 4:
                return bytearray()
            return bytearray(data[pos + 8:pos + 4 + recd_len])
        
        return None

    def connect(self):
        ret = self.send_command('CONNECT')
        
        if len(ret) < 12:
            raise FlashError("Invalid CONNECT response")
        
        ver_bytes, start_addr, self.block_size = struct.unpack("<4sII", ret[:12])
        self.app_start_addr = start_addr
        proto_version = tuple([v for v in reversed(ver_bytes[:3])])
        proto_str = ".".join([str(v) for v in proto_version])
        
        mcu_info = ret[12:].rstrip(b'\x00')
        if proto_version >= (1, 1, 0):
            parts = mcu_info.split(b'\x00', maxsplit=1)
            self.mcu_type = parts[0].decode()
        else:
            self.mcu_type = mcu_info.decode()
        
        return proto_str

    def flash(self):
        """Flash firmware with Rich progress bar."""
        with open(self.firmware_path, 'rb') as f:
            path = pathlib.Path(self.firmware_path)
            expected = BUNDLED_CHECKSUMS.get(path.name)
            if expected is not None or path.resolve().parent == pathlib.Path(__file__).resolve().parent / "firmware":
                if hashlib.sha256(f.read()).hexdigest() != expected:
                    raise ValueError("Bundled firmware checksum mismatch: " + path.name)
            f.seek(0, os.SEEK_END)
            self.file_size = f.tell()
            f.seek(0)
            
            flash_addr = self.app_start_addr
            total_blocks = (self.file_size + self.block_size - 1) // self.block_size
            
            with Progress(
                SpinnerColumn(),
                TextColumn("[cyan]Flashing"),
                BarColumn(bar_width=30),
                TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
                TimeRemainingColumn(),
                console=console,
            ) as progress:
                task = progress.add_task("flash", total=total_blocks)
                
                while True:
                    buf = f.read(self.block_size)
                    if not buf:
                        break
                    if len(buf) < self.block_size:
                        buf += b'\xFF' * (self.block_size - len(buf))
                    
                    self.fw_sha.update(buf)
                    prefix = struct.pack('<I', flash_addr)
                    
                    for retry in range(3):
                        try:
                            resp = self.send_command('SEND_BLOCK', prefix + buf, tries=3, timeout=5.0)
                            recd_addr, = struct.unpack('<I', resp[:4])
                            if recd_addr == flash_addr:
                                break
                        except FlashError:
                            if retry == 2:
                                raise FlashError(f"Flash failed at 0x{flash_addr:X}")
                        time.sleep(0.1)
                    else:
                        raise FlashError(f"Flash failed at 0x{flash_addr:X}")
                    
                    flash_addr += self.block_size
                    self.block_count += 1
                    progress.update(task, completed=self.block_count)
        
        resp = self.send_command('SEND_EOF')
        pages, = struct.unpack('<I', resp[:4])
        console.print(f"[green]✓[/green] Write complete: {pages} pages")

    def verify(self):
        """Verify firmware with Rich progress bar."""
        ver_sha = hashlib.sha1()
        
        with Progress(
            SpinnerColumn(),
            TextColumn("[cyan]Verifying"),
            BarColumn(bar_width=30),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TimeRemainingColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("verify", total=self.block_count)
            
            for i in range(self.block_count):
                addr = i * self.block_size + self.app_start_addr
                resp = self.send_command('REQUEST_BLOCK', struct.pack('<I', addr))
                ver_sha.update(resp[4:])
                progress.update(task, completed=i + 1)
        
        if ver_sha.hexdigest() != self.fw_sha.hexdigest():
            raise FlashError("Verification failed!")
        console.print(f"[green]✓[/green] Verified: [dim]{self.fw_sha.hexdigest()[:16]}...[/dim]")

    def finish(self):
        self.send_command('COMPLETE')

# ============================================================================
# Firmware Selection
# ============================================================================

def _print_unsupported_device(detected_mcu: Optional[str] = None):
    """Print error message for unsupported devices."""
    console.print()
    if detected_mcu:
        console.print(f"[red]ERROR:[/red] Unsupported device detected: [yellow]{detected_mcu}[/yellow]")
    else:
        console.print("[red]ERROR:[/red] No supported device found")
    console.print()
    console.print("This tool only supports:")
    console.print("  [cyan]•[/cyan] Cartographer V4 (STM32G431)")
    console.print("  [cyan]•[/cyan] Cartographer V3 / Survey (STM32F042)")
    console.print()

V3_610_CHECKSUMS = {
    "CartographerV3_6.1.0_USB_full_8kib_offset.bin":
        "450f618396c837932c83b403a76d1bd912c04af68fdb543eb9fc11f1257847b4",
    "CartographerV3_6.1.0_USB_lite_8kib_offset.bin":
        "461cd887cf31aecc0d7ec959d99b6df3901b43e8ad6e326a9a58064a6ca3e262",
}

V4_PLUGIN_CHECKSUMS = {
    "CartographerV4_6.3.0_USB_full_8kib_offset.bin":
        "0df98daf160483f569b3e8bb0e99c3a3321745c9eb83fc3db1b4e1e6bb9d64d3",
    "CartographerV4_6.3.0_USB_lite_8kib_offset.bin":
        "44e984fb6f972ad141f12eb458caed1647ec7cac0997afc908ee6bd5444a3a51",
    "CartographerV4_6.2.0_USB_full_8kib_offset.bin":
        "b0c059dc063ff0f6ae0a4bdaa284073598647c27082d0106771f1a5cf9caf383",
    "CartographerV4_6.2.0_USB_lite_8kib_offset.bin":
        "45d4e6f8b520ecb5412fadb358e15974012e6b9935236bfe612af1bf63a532c4",
}


LEGACY_CHECKSUMS = {
    "Cartographer_V4_USB_8kib_offset.bin":
        "e44bb359a1ae56e79a3ee3ba1f1564fc949702dab45234ee025ff2cd0ea8e351",
    "CartographerV4_6.0.0_USB_full_8kib_offset.bin":
        "6487e285e1186688cdad51387acf3da6f647a5f6355c0ad576e315cc2307df63",
    "CartographerV4_6.0.0_USB_lite_8kib_offset.bin":
        "efd76b888ef06ea1c3ae2ea6066f1b5f65a9bf65e6b433b9f675ab5b6415cf1e",
    "Survey_Cartographer_K1_USB_8kib_offset.bin":
        "bbe149dfd59512458e07d3b5a4936118d75cd52b0d850e8ad4446482f1e09aee",
    "Survey_Cartographer_USB_8kib_offset.bin":
        "a137f51457ea32601d8882bee437926618ee520b6dee8d709e6b98fe6e938fdb",
}
BUNDLED_CHECKSUMS = {**V3_610_CHECKSUMS, **V4_PLUGIN_CHECKSUMS, **LEGACY_CHECKSUMS}


def format_firmware_label(version: str, variant: Optional[str] = None) -> str:
    """Make the firmware's implicit Full/Lite variant explicit in the UI."""
    label = version.strip()
    if re.search(r"\blite$", label, re.IGNORECASE):
        return re.sub(r"\s+lite$", "", label, flags=re.IGNORECASE) + " (Lite)"
    if label.upper() == "CARTOGRAPHER 6.3.0":
        return f"{label} ({variant})" if variant in ("Full", "Lite") else label
    if re.search(r"\bcartographer\b", label, re.IGNORECASE):
        return label + " (Full)"
    return label


MANAGED_PLUGIN_DIR = pathlib.Path("/mnt/UDISK/root/cartographer3d-plugin")
AUDITED_CONSTANTS_SHA256 = "5d413961b8daa0ae14ed2dbc78688d01c8e5f9421a0b44608c1cc5d1cc47bea1"


def plugin_support_error() -> Optional[str]:
    """Read the same managed checkout that the K2 Klipper shim imports."""
    source = MANAGED_PLUGIN_DIR / "src/cartographer/mcu/constants.py"
    try:
        data = source.read_bytes().replace(b"\r\n", b"\n")
    except OSError as error:
        return f"Cannot read required plugin source: {source}\n{error}"
    actual = hashlib.sha256(data).hexdigest()
    if actual != AUDITED_CONSTANTS_SHA256:
        return (f"Plugin source has not passed the V4 6.2/6.3 compatibility audit: {source}\n"
                f"Expected SHA-256: {AUDITED_CONSTANTS_SHA256}\nActual SHA-256: {actual}")
    return None


def v4_plugin_supported() -> bool:
    """Fail closed unless the managed plugin has the audited 1.6 divisor code.

    Check source without importing printer modules or trusting the fork's
    legacy 1.5 version label. Future changes require a fresh compatibility audit.
    """
    return plugin_support_error() is None


def plugin_prepare_idle_error() -> Optional[str]:
    """Do not change an existing plugin checkout during a print or pause."""
    api = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125").rstrip("/")
    try:
        with urllib.request.urlopen(
                api + "/printer/objects/query?print_stats&virtual_sdcard", timeout=3) as response:
            status = json.load(response)["result"]["status"]
        state = status["print_stats"]["state"]
        active = status["virtual_sdcard"]["is_active"]
        if state not in ("standby", "complete", "cancelled", "error") or active is not False:
            return "Printer is printing, paused, or not idle; finish/cancel the job before preparing the plugin."
    except (OSError, ValueError, KeyError, TypeError) as error:
        return f"Could not verify printer idle state through Moonraker: {error}"
    return None


def live_v42_detected() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:7125/printer/carto_chip_id/read",
                                    timeout=2) as response:
            result = json.load(response)["result"]
            if result["status"] == "busy":
                raise FlashError("Cartographer is busy. Wait for the printer to be idle before flashing.")
            return result["status"] == "ok" and result["who_am_i"] == 0x44
    except (OSError, ValueError, KeyError, TypeError):
        return False


def requires_v42(path: pathlib.Path) -> bool:
    return path.name in V4_PLUGIN_CHECKSUMS and path.name.startswith("CartographerV4_6.3.0_")


def prepare_plugin_for_flash(args) -> bool:
    """Prepare software only, before service stops or entering Katapult.

    Explicit legacy/custom firmware paths do not require V4 6.2/6.3 support.
    The interactive recommended-firmware flow checks/prepares it up front.
    """
    if args.firmware:
        path = pathlib.Path(args.firmware)
        if "combined" in path.name.lower() or path.name.lower().startswith("katapult_plus_"):
            console.print("Combined images are for STM32 DFU recovery only.")
            return False
        # An explicit copy of a bundled V4 image needs the same checks even
        # when the user renamed the file. Flash the checksum-verified bundle.
        if path.name not in V4_PLUGIN_CHECKSUMS:
            try:
                data = path.read_bytes()
            except OSError as error:
                console.print(f"Cannot read the selected firmware: {error}", markup=False)
                return False
            if hashlib.sha256(data[8192:]).hexdigest() in BUNDLED_CHECKSUMS.values():
                console.print("This image includes the bootloader. Use STM32 DFU recovery.")
                return False
            digest = hashlib.sha256(data).hexdigest()
            name = next((name for name, expected in V4_PLUGIN_CHECKSUMS.items()
                         if digest == expected), None)
            if name is None:
                return True
            args.firmware = str(pathlib.Path(__file__).parent / "firmware" / name)
    if v4_plugin_supported():
        return True
    console.print("[yellow]Firmware plugin prerequisite is not ready.[/yellow]")
    console.print(plugin_support_error(), markup=False)
    console.print("Preparing the plugin only downloads/fast-forwards its managed checkout. "
                  "It does not enable Cartographer, change printer configuration, or restart services.")
    try:
        answer = Prompt.ask("Prepare/refresh the managed Cartographer plugin now?",
                            choices=["y", "n"], default="n")
    except (EOFError, KeyboardInterrupt):
        return False
    if answer != "y":
        console.print("Preflight stopped; no firmware written or USB mode changed.")
        return False
    # A new checkout cannot replace code loaded from this managed path and
    # may be prepared before Moonraker itself is installed. Refreshing an
    # existing checkout requires a verified idle printer.
    if MANAGED_PLUGIN_DIR.exists():
        error = plugin_prepare_idle_error()
        if error:
            console.print(error, markup=False)
            return False
    installer = pathlib.Path(__file__).resolve().parents[1] / "install_plugin.sh"
    if not installer.is_file():
        console.print(f"Plugin preparation script missing: {installer}", markup=False)
        return False
    try:
        result = subprocess.run(["sh", str(installer), str(MANAGED_PLUGIN_DIR)], check=False)
    except OSError as error:
        console.print(f"Plugin preparation could not run: {error}", markup=False)
        return False
    if result.returncode:
        console.print("Plugin preparation failed. Preserve any local edits/divergent commits, "
                      "check network access, and retry. No USB mode change or firmware write was requested.")
        return False
    error = plugin_support_error()
    if error:
        console.print(error, markup=False)
        console.print("Prepared source still fails the compatibility audit; firmware flashing is blocked.")
        return False
    console.print("[green]Plugin prerequisite verified; continuing to USB/Katapult flashing.[/green]")
    return True


def prompt_firmware(mcu: str, proto_str: str, fw_version: Optional[str] = None,
                    v42_confirmed: bool = False) -> Optional[pathlib.Path]:
    """Display firmware selection menu."""
    script_dir = pathlib.Path(__file__).parent.resolve()
    
    # Determine MCU info
    if mcu == "stm32g431xx":
        device_name = "Cartographer V4.2" if v42_confirmed else "Cartographer V4"
        device_chip = "STM32G431"
        options = [
            ("1", "V4 6.2.0 Full", "Recommended for K2 (2x sampling rate); recalibrate",
             script_dir / "firmware" / "CartographerV4_6.2.0_USB_full_8kib_offset.bin"),
            ("2", "V4 6.2.0 Lite", "Current conservative option; recalibrate",
             script_dir / "firmware" / "CartographerV4_6.2.0_USB_lite_8kib_offset.bin"),
            ("3", "Abort", "Exit bootloader mode", None),
            ("4", "V4 6.0.0 Full", "Legacy rollback (2x sampling rate); recalibrate",
             script_dir / "firmware" / "CartographerV4_6.0.0_USB_full_8kib_offset.bin"),
            ("5", "V4 6.0.0 Lite", "Legacy conservative rollback; recalibrate",
             script_dir / "firmware" / "CartographerV4_6.0.0_USB_lite_8kib_offset.bin"),
        ]
        if v42_confirmed:
            options.extend([
                ("6", "V4.2 optional 6.3.0 Full", "For the onboard LIS2DW accelerometer",
                 script_dir / "firmware" / "CartographerV4_6.3.0_USB_full_8kib_offset.bin"),
                ("7", "V4.2 optional 6.3.0 Lite", "Lower sampling rate with LIS2DW support",
                 script_dir / "firmware" / "CartographerV4_6.3.0_USB_lite_8kib_offset.bin"),
            ])
    elif mcu == "stm32f042x6":
        device_name = "Cartographer V3 / Survey"
        device_chip = "STM32F042"
        options = [
            ("1", "V3 6.1.0 Full", "Recommended for K2 (2x sampling rate); recalibrate",
             script_dir / "firmware" / "CartographerV3_6.1.0_USB_full_8kib_offset.bin"),
            ("2", "V3 6.1.0 Lite", "Current conservative option; recalibrate",
             script_dir / "firmware" / "CartographerV3_6.1.0_USB_lite_8kib_offset.bin"),
            ("3", "Abort", "Exit bootloader mode", None),
            ("4", "V3 5.1.0 Full", "Legacy rollback (2x sampling rate); recalibrate",
             script_dir / "firmware" / "Survey_Cartographer_USB_8kib_offset.bin"),
            ("5", "V3 5.1.0 Lite", "Legacy conservative rollback; recalibrate",
             script_dir / "firmware" / "Survey_Cartographer_K1_USB_8kib_offset.bin"),
        ]
    else:
        _print_unsupported_device(mcu)
        return None
    
    # Build info panel
    info_text = Text()
    info_text.append("Device: ", style="dim")
    info_text.append(f"{device_name} ({device_chip})\n", style="cyan")
    info_text.append("Protocol: ", style="dim")
    info_text.append(f"{proto_str}")
    if fw_version:
        info_text.append("\n")
        info_text.append("Current Firmware: ", style="dim")
        info_text.append(fw_version, style="bold")
    
    console.print()
    console.print(Panel(info_text, title="[bold]Connected[/bold]", border_style="green", padding=(0, 1)))
    
    # Build menu table
    table = Table(box=box.ROUNDED, show_header=False, border_style="dim", padding=(0, 1))
    table.add_column("Key", style="bold yellow", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Description", style="dim")
    
    for key, name, desc, path in options:
        table.add_row(key, name, desc)
    
    console.print()
    console.print("[bold yellow]Select Firmware to Flash[/bold yellow]")
    console.print(table)
    
    # Get default option name (strip Rich markup)
    default_name = re.sub(r'\[/?[^\]]+\]', '', options[0][1])
    
    # Two-part beginner-friendly prompt
    console.print()
    console.print(f"[dim]Default:[/dim] [bold]{default_name}[/bold]", highlight=False)
    choice = Prompt.ask(
        "Press Enter to flash default, or type a listed option then Enter",
        choices=[""] + [option[0] for option in options],
        default="",
        show_choices=False,
        show_default=False
    )
    
    # Empty string or "1" means default
    if choice == "" or choice == "1":
        choice = "1"
    
    # Get selected option
    for key, name, _, path in options:
        if key == choice:
            if path is None:
                return "ABORT"
            if not path.is_file():
                console.print(f"[red]✗[/red] Firmware not found: [yellow]{path.name}[/yellow]")
                return None
            if path.name in V4_PLUGIN_CHECKSUMS and not v4_plugin_supported():
                console.print("[red]V4 6.2/6.3 requires the audited sensor-frequency support. "
                              "Refresh the K2 Cartographer plugin before flashing.[/red]")
                console.print(plugin_support_error(), markup=False)
                return None
            expected = BUNDLED_CHECKSUMS.get(path.name)
            if not expected or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                console.print("[red]Firmware checksum mismatch; refusing to flash.[/red]")
                return None
            clean_name = re.sub(r'\[/?[^\]]+\]', '', name)
            console.print(f"[green]✓[/green] Selected: [bold]{clean_name}[/bold]")
            return path
    
    return None

# ============================================================================
# Version Detection
# ============================================================================


def read_630_variant(flasher) -> Optional[str]:
    """Compare one Katapult flash block with both bundled 6.3 USB applications."""
    size = flasher.block_size
    offset = (0x4DB8 // size) * size
    address = struct.pack("<I", flasher.app_start_addr + offset)
    try:
        response = flasher.send_command("REQUEST_BLOCK", address, tries=2, timeout=0.5)
        if not response or response[:4] != address or len(response) != size + 4:
            return None
        images = pathlib.Path(__file__).resolve().parent / "firmware"
        matches = []
        for variant in ("Full", "Lite"):
            path = images / f"CartographerV4_6.3.0_USB_{variant.lower()}_8kib_offset.bin"
            with path.open("rb") as image:
                image.seek(offset)
                if image.read(size) == response[4:]:
                    matches.append(variant)
        return matches[0] if len(matches) == 1 else None
    except (OSError, FlashError):
        return None


def scan_flash_for_version(flasher, mcu_type: str = ""):
    """
    Quick check for Klipper data dictionary at known offsets.
    
    Offsets are ordered by MCU type for faster detection:
    - V3 (stm32f042x6): 6.1.0 Full/Lite, then 5.1.0
    - V4 (stm32g431xx): 0x7174 (6.2.0), 0x741C (6.3.0), 0x5B98 (6.0.0), then legacy offsets
    """
    import zlib
    import json
    
    # Order offsets by MCU type for faster detection
    if mcu_type == "stm32f042x6":  # V3
        offsets = [0x44F4, 0x4504, 0x4C50, 0x5B98, 0x5B38]
    elif mcu_type == "stm32g431xx":  # V4
        offsets = [0x7174, 0x741C, 0x5B98, 0x5B38, 0x4C50]  # 6.2, 6.3, legacy
    else:
        offsets = [0x5B98, 0x5B38, 0x4C50]  # Default: newest first
    
    ZLIB_SIGNATURES = [b'\x78\x9c', b'\x78\xda', b'\x78\x01']
    
    block_size = flasher.block_size
    base_addr = flasher.app_start_addr
    
    for offset in offsets:
        try:
            start_block = offset // block_size
            data = bytearray()
            
            for i in range(64):
                addr = base_addr + ((start_block + i) * block_size)
                try:
                    resp = flasher.send_command('REQUEST_BLOCK', struct.pack('<I', addr), tries=2, timeout=0.5)
                    if resp and len(resp) > 4:
                        data.extend(resp[4:])
                except:
                    break
            
            if not data:
                continue
            
            data_start_offset = start_block * block_size
            local_offset = offset - data_start_offset
            
            for sig in ZLIB_SIGNATURES:
                for check_offset in range(max(0, local_offset - 16), min(len(data) - 100, local_offset + 16)):
                    if data[check_offset:check_offset + 2] == sig:
                        for end in range(200, min(len(data) - check_offset, 6000), 100):
                            try:
                                decompressed = zlib.decompress(bytes(data[check_offset:check_offset + end]))
                                info = json.loads(decompressed)
                                if isinstance(info, dict) and ('version' in info or 'build_versions' in info):
                                    return info
                            except:
                                continue
        except:
            continue
    
    return None


# ============================================================================
# Bootloader Entry
# ============================================================================

def enter_bootloader(dev) -> bool:
    """Send 1200 baud reset to enter Katapult."""
    try:
        # Detach kernel driver first if active
        for iface in [0, 1]:
            try:
                if dev.is_kernel_driver_active(iface):
                    dev.detach_kernel_driver(iface)
            except:
                pass
        
        dev.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, 0x0001, 0, None)
        dev.ctrl_transfer(0x21, SET_LINE_CODING, 0, 0, struct.pack('<IBBB', 1200, 0, 0, 8))
        try:
            dev.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, 0x0000, 0, None)
        except usb.core.USBError:
            pass
        return True
    except usb.core.USBError as e:
        console.print(f"[red]✗[/red] USB error: {e}")
        return False

# ============================================================================
# Main
# ============================================================================

def show_banner():
    """Display the application banner."""
    console.print()
    console.print(Panel.fit(
        "[bold]Cartographer Flasher[/bold]",
        border_style="cyan",
        padding=(0, 2)
    ))
    console.print()

def wait_for_exit():
    """Wait for user to press Enter before exiting alternate screen."""
    console.print()
    console.print("[dim]Press Enter to exit...[/dim]")
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass

def main():
    parser = argparse.ArgumentParser(description="Cartographer Flasher (Direct USB)")
    parser.add_argument("-f", "--firmware", help="Firmware file path")
    parser.add_argument("--check-plugin", action="store_true",
                        help="Check the managed V4 6.2/6.3 plugin prerequisite without USB access or changes")
    args = parser.parse_args()

    # Keep prerequisite errors on the normal terminal, before USB manipulation
    # or the alternate-screen UI can hide them from the installer transcript.
    if args.check_plugin:
        error = plugin_support_error()
        console.print(error or "Audited V4 6.2/6.3 plugin prerequisite verified.", markup=False)
        return 3 if error else 0
    if not prepare_plugin_for_flash(args):
        return 3
    
    # Enter alternate screen buffer (like nano/vim)
    print("\033[?1049h", end="", flush=True)
    
    try:
        return _main_inner(args)
    finally:
        # Exit alternate screen buffer - restores previous terminal view
        print("\033[?1049l", end="", flush=True)
        # Clear the "Loading..." line
        print("\033[1A\033[2K", end="", flush=True)

def _main_inner(args):
    """Main logic, runs inside alternate screen buffer."""
    show_banner()
    
    # Check device state
    already_in_katapult = False
    v42_detected = False
    dev = device_present(KATAPULT_VID, KATAPULT_PID)
    if dev:
        if (device_present(KLIPPER_VID, KLIPPER_PID) or
                len(list(usb.core.find(find_all=True, idVendor=KATAPULT_VID, idProduct=KATAPULT_PID))) != 1):
            console.print("Connect a single Cartographer before flashing.")
            return 3
        already_in_katapult = True
        if args.firmware and requires_v42(pathlib.Path(args.firmware)):
            console.print("Firmware 6.3.0 requires live V4.2 detection before entering Katapult.")
            return 3
        console.print("[yellow]●[/yellow] Device in Katapult bootloader mode")
    else:
        dev = device_present(KLIPPER_VID, KLIPPER_PID)
        if not dev:
            _print_unsupported_device()
            return 1
        
        console.print("[green]●[/green] Device running Klipper")
        if len(list(usb.core.find(find_all=True, idVendor=KLIPPER_VID, idProduct=KLIPPER_PID))) != 1:
            console.print("Connect a single Cartographer before flashing.")
            return 3
        try:
            v42_detected = live_v42_detected()
        except FlashError as error:
            console.print(str(error), markup=False)
            return 3
        if args.firmware and not v42_detected and requires_v42(pathlib.Path(args.firmware)):
            console.print("Firmware 6.3.0 requires live V4.2 detection before entering Katapult.")
            return 3
        
        with console.status("[bold blue]Stopping services...") as status:
            stop_services()
        
        dev = device_present(KLIPPER_VID, KLIPPER_PID)
        if not dev:
            console.print("[red]✗[/red] Device disappeared!")
            start_services()
            return 1
        
        with console.status("[bold blue]Entering bootloader...") as status:
            if not enter_bootloader(dev):
                start_services()
                return 1
            
            # Wait for Katapult
            for i in range(20):
                time.sleep(0.5)
                status.update(f"[bold blue]Waiting for bootloader{'.' * (i % 4 + 1)}")
                dev = device_present(KATAPULT_VID, KATAPULT_PID)
                if dev:
                    break
            else:
                console.print("[red]✗[/red] Bootloader timeout!")
                start_services()
                return 1
        
        console.print("[green]✓[/green] Bootloader ready")
        

    
    # Open USB device directly
    usb_dev = USBDevice(dev)
    flasher = None
    try:
        usb_dev.setup()
        
        # If device was already in Katapult (from a previous interrupted session),
        # do a hard USB reset to recover from weird state
        if already_in_katapult:
            with console.status("[bold blue]Resetting device..."):
                usb_dev.hard_reset()
                usb_dev.close()
                
                time.sleep(1)
                dev = device_present(KATAPULT_VID, KATAPULT_PID)
                if not dev:
                    for _ in range(10):
                        time.sleep(0.5)
                        dev = device_present(KATAPULT_VID, KATAPULT_PID)
                        if dev:
                            break
                    if not dev:
                        console.print("[red]✗[/red] Device not found after reset!")
                        return 1
                
                usb_dev = USBDevice(dev)
                usb_dev.setup()
        
        flasher = DirectFlasher(usb_dev, None)
        flasher.prime()
        
        with console.status("[bold blue]Getting device info..."):
            proto_str = flasher.connect()
            
            # Try to get firmware version
            fw_version = None
            try:
                version_info = scan_flash_for_version(flasher, flasher.mcu_type)
                if version_info and 'version' in version_info:
                    variant = None
                    if (version_info["version"] == "CARTOGRAPHER 6.3.0"
                            and flasher.mcu_type == "stm32g431xx"):
                        variant = read_630_variant(flasher)
                    fw_version = format_firmware_label(version_info["version"], variant)
            except:
                pass
        
        console.print("[green]✓[/green] Device info retrieved")
        
        # Firmware selection
        if args.firmware:
            fw_path = pathlib.Path(args.firmware)
            console.print(f"[green]✓[/green] Using: [bold]{fw_path.name}[/bold]")
            # Do not let -f bypass the compatibility check for bundled V4 6.2/6.3.
            if fw_path.name in V4_PLUGIN_CHECKSUMS and flasher.mcu_type != "stm32g431xx":
                console.print("This V4 USB image requires a Cartographer STM32G431.")
                fw_path = None
            elif fw_path.name in V4_PLUGIN_CHECKSUMS and not v4_plugin_supported():
                console.print(plugin_support_error(), markup=False)
                fw_path = None
        else:
            fw_path = prompt_firmware(flasher.mcu_type, proto_str, fw_version, v42_detected)
        
        if fw_path == "ABORT":
            console.print("[yellow]●[/yellow] Aborting...")
            flasher.finish()
            console.print("[green]✓[/green] Device returned to normal mode")
            wait_for_exit()
            # Let the installer distinguish a clean cancellation from a
            # completed flash.  A cancelled flash must not trigger the
            # protected firmware restart used to load newly flashed code.
            return 2
        
        if not fw_path:
            # Selection/preflight refusal is not a failed firmware write. The
            # device may already be in Katapult, so leave it cleanly before
            # restarting services. Retain the explanation until acknowledged.
            try:
                flasher.finish()
                console.print("No firmware written; device returned to normal mode.")
            except Exception as error:
                console.print(f"No firmware written; could not exit Katapult: {error}", markup=False)
                console.print("Unplug/replug the probe or power-cycle before continuing. "
                              "DFU is not automatically required for a preflight refusal.")
                wait_for_exit()
                return 4
            wait_for_exit()
            return 3
        
        flasher.firmware_path = fw_path
        

        console.print()
        flasher.flash()
        flasher.verify()
        flasher.finish()
        
        console.print()
        console.print(Panel.fit(
            "[bold green]✓ Programming Complete![/bold green]",
            border_style="green",
            padding=(0, 2)
        ))
        wait_for_exit()
        return 0
    
    except KeyboardInterrupt:
        console.print()
        console.print("[yellow]⚠[/yellow] [bold]Interrupted![/bold]")
        try:
            if flasher is not None:
                try:
                    flasher.finish()
                    console.print("[green]✓[/green] Device returned to normal mode")
                except:
                    console.print("[yellow]⚠[/yellow] Could not exit bootloader cleanly")
        except:
            pass
        return 130
        
    except FlashError as e:
        console.print(f"\n[red]✗[/red] [bold red]ERROR:[/bold red] {e}")
        return 1
    finally:
        usb_dev.close()
        time.sleep(1)
        start_services()

if __name__ == '__main__':
    sys.exit(main())
