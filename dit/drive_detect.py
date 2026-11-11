#!/usr/bin/env python3
"""Drive detection for the 2T5 Assets Catalogue disk index.

Vendored and adapted from Command Center (`drives_api._detect_drives` and
`_get_diskutil_info`); nothing here imports Command Center, and nothing here
writes anywhere. Everything is read-only: `ls /Volumes`, `diskutil info`,
`ioreg -a` (read-only system queries), `statfs`.

What changed relative to Command Center, and why
  * CC stored the VOLUME UUID in `serial_number` when no serial was found.
    That put a UUID where an asset serial belongs and made serial matching
    meaningless. Here `serial_number` is only ever a real device serial,
    `volume_uuid` is its own field.
  * `diskutil` does not print a device serial for USB disks on current macOS
    (verified 2026-10-16: no "Serial Number" key anywhere). The serial lives
    in the I/O Registry on the USB device that parents the whole-disk
    IOMedia node, so `ioreg -a -r -c IOUSBHostDevice -l` is parsed for it.
  * Several USB bridges report a serial as hex-encoded ASCII
    ("323534353241343032313432" is "25452A402142", the printed label).
    The raw value stays in `serial_number`; the decoded form goes to
    `serial_alt` so that either can be matched to an asset.
  * A zero UUID (00000000-0000-...) is treated as "no UUID".
  * `total_bytes` prefers the VOLUME total, not the whole-disk size.
  * Identity matching is hardware_id first (so renamed and reformatted
    drives keep their row), but when two volumes on one physical disk share a
    hardware_id the volume UUID, then the name, tells them apart.
"""

import os
import plistlib
import re
import shutil
import subprocess
import time

from . import sysguard

SYSTEM_VOLUME_NAMES = {
    'Macintosh HD', 'Macintosh HD - Data', 'Preboot', 'Recovery', 'VM',
    'Update', 'com.apple',
}

# Optional non-/Volumes folders the owner decided are scannable (read-only, metadata-only). None unless DIT_EXTRA_PATHS names them.
def _extra_paths_from_env():
    """DIT_EXTRA_PATHS = "Label|/path;Label2|~/path": folders outside /Volumes the owner chose to list. Empty on any install that does not set it."""
    out = []
    for part in os.environ.get('DIT_EXTRA_PATHS', '').split(';'):
        label, sep, path = part.partition('|')
        if sep and label.strip() and path.strip():
            out.append((label.strip(), os.path.expanduser(path.strip())))
    return out


DEFAULT_EXTRA_PATHS = _extra_paths_from_env()

_ZERO_UUID = re.compile(r'^[0\-]+$')
_BYTES_RE = re.compile(r'\((\d+)\s+Bytes\)')


_SYSTEM_DIRS = ("/usr/sbin", "/sbin", "/usr/bin", "/bin")


def _resolve(prog):
    """launchd gives the service a PATH without /usr/sbin, where diskutil and ioreg live: without this every serial / UUID came back empty
    and no drive could be matched to the register. Fixed system locations first."""
    if os.path.isabs(prog):
        return prog
    for d in _SYSTEM_DIRS:
        p = os.path.join(d, prog)
        if os.access(p, os.X_OK):
            return p
    return prog


def _run(cmd, timeout=15):
    """Run a read-only system command. Returns stdout bytes, or None on any
    failure. Tests replace this function."""
    cmd = [_resolve(cmd[0])] + list(cmd[1:])
    try:
        r = sysguard.run(cmd, capture_output=True, timeout=timeout)         # the one gateway for drive tools: the fake volume layer in test mode, the A001 stop (dit/sysguard.py)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def is_system_volume(name):
    return name in SYSTEM_VOLUME_NAMES or name.startswith('com.apple')


def clean_uuid(val):
    if not val:
        return None
    val = val.strip()
    if not val or _ZERO_UUID.match(val):
        return None
    return val.upper()


def decode_hex_serial(serial):
    """'323534...' (hex of printable ASCII) -> '25452A402142', else None."""
    if not serial or len(serial) < 6 or len(serial) % 2:
        return None
    if not re.fullmatch(r'[0-9A-Fa-f]+', serial):
        return None
    try:
        text = bytes.fromhex(serial).decode('ascii')
    except (ValueError, UnicodeDecodeError):
        return None
    if not re.fullmatch(r'[A-Za-z0-9._\-]+', text):
        return None
    return text


def whole_disk(device_identifier):
    """'disk10s2' -> 'disk10'."""
    if not device_identifier:
        return None
    m = re.match(r'(disk\d+)', device_identifier)
    return m.group(1) if m else None


def _kv_lines(text):
    for line in text.splitlines():
        line = line.strip()
        if ':' not in line:
            continue
        key, _, val = line.partition(':')
        yield key.strip(), val.strip()


def _bytes_of(val):
    m = _BYTES_RE.search(val)
    return int(m.group(1)) if m else None


def parse_diskutil_info(text):
    """Parse `diskutil info <volume-or-disk>` text into a flat dict.

    Pure function (tested with canned output). Keys present only when found:
    device_identifier, volume_name, filesystem, total_bytes, used_bytes,
    volume_uuid, device_model, serial, is_ssd, smart_status, protocol,
    apfs_physical_store, mount_point.
    """
    info = {}
    total_vol = total_cont = disk_size = None
    used_vol = free_vol = free_cont = None
    for key, val in _kv_lines(text):
        if key == 'Device Identifier':
            info['device_identifier'] = val
        elif key == 'Volume Name':
            info['volume_name'] = val
        elif key == 'Mount Point':
            info['mount_point'] = val
        elif key == 'Device / Media Name':
            info['device_model'] = val
        elif key == 'File System Personality':
            info['filesystem'] = val
        elif key == 'Type (Bundle)' and 'filesystem' not in info:
            info['filesystem'] = val
        elif key == 'Volume UUID':
            info['volume_uuid'] = clean_uuid(val)
        elif key == 'Volume Total Space':
            total_vol = _bytes_of(val)
        elif key == 'Container Total Space':
            total_cont = _bytes_of(val)
        elif key in ('Disk Size', 'Total Size'):
            disk_size = _bytes_of(val)
        elif key == 'Volume Used Space':
            used_vol = _bytes_of(val)
        elif key == 'Volume Free Space':
            free_vol = _bytes_of(val)
        elif key == 'Container Free Space':
            free_cont = _bytes_of(val)
        elif key in ('Serial Number', 'Device Serial Number'):
            if val and val.lower() not in ('not applicable', 'none', 'n/a'):
                info['serial'] = val
        elif key == 'Solid State':
            # 'Info not available' on USB-SATA bridges: stays None, never guessed.
            info['is_ssd'] = 1 if val == 'Yes' else (0 if val == 'No' else None)
        elif key == 'SMART Status':
            info['smart_status'] = val
        elif key == 'Protocol':
            info['protocol'] = val
        elif key == 'APFS Physical Store':
            info['apfs_physical_store'] = val
    total = total_vol or total_cont or disk_size
    if total:
        info['total_bytes'] = total
    if used_vol is not None:
        info['used_bytes'] = used_vol
    elif total and free_vol is not None:
        info['used_bytes'] = total - free_vol
    elif total and free_cont is not None:
        info['used_bytes'] = total - free_cont
    return info


def parse_ioreg_usb(plist_bytes):
    """Map whole-disk BSD name -> {'serial', 'product'} from
    `ioreg -a -r -c IOUSBHostDevice -l` output (XML plist). The serial is the
    one on the nearest USB ancestor of the whole-disk IOMedia node."""
    out = {}
    if not plist_bytes:
        return out
    try:
        data = plistlib.loads(plist_bytes)
    except Exception:
        return out
    if isinstance(data, dict):
        data = [data]

    def walk(node, serial, product):
        if not isinstance(node, dict):
            return
        serial = (node.get('USB Serial Number')
                  or node.get('kUSBSerialNumberString') or serial)
        product = (node.get('USB Product Name')
                   or node.get('kUSBProductString') or product)
        if node.get('IOObjectClass') == 'IOMedia' and node.get('Whole') \
                and node.get('BSD Name'):
            out[node['BSD Name']] = {'serial': (serial or '').strip() or None,
                                     'product': product}
        for child in node.get('IORegistryEntryChildren', []) or []:
            walk(child, serial, product)

    for top in data:
        walk(top, None, None)
    return out


_ioreg_cache = {'t': 0.0, 'data': None}


def usb_serials(max_age=5.0):
    """BSD whole-disk name -> USB serial/product, cached a few seconds so a
    detect pass over N volumes runs ioreg once."""
    now = time.monotonic()
    if _ioreg_cache['data'] is not None and now - _ioreg_cache['t'] < max_age:
        return _ioreg_cache['data']
    data = parse_ioreg_usb(_run(['ioreg', '-a', '-r', '-c', 'IOUSBHostDevice', '-l']))
    _ioreg_cache['t'] = now
    _ioreg_cache['data'] = data
    return data


def clear_cache():
    _ioreg_cache['data'] = None


def get_disk_info(mount_path):
    """Full identity/capacity info for one mounted volume (read-only).

    Returns keys: device_model, serial_number, serial_alt, hardware_id,
    volume_uuid, filesystem, total_bytes, used_bytes, is_ssd, smart_status,
    protocol, bsd_name. Missing facts are None / absent.
    """
    raw = _run(['diskutil', 'info', mount_path], timeout=10)
    out = {}
    if raw is None:
        try:
            usage = shutil.disk_usage(mount_path)
            out['total_bytes'] = usage.total
            out['used_bytes'] = usage.used
        except OSError:
            pass
        return out

    vol = parse_diskutil_info(raw.decode('utf-8', 'replace'))
    dev_id = vol.get('device_identifier')
    for k in ('filesystem', 'total_bytes', 'used_bytes', 'volume_uuid',
              'is_ssd', 'smart_status', 'protocol', 'device_model'):
        out[k] = vol.get(k)
    out['bsd_name'] = dev_id
    serial = vol.get('serial')

    # APFS volumes live in a synthesized container; the hardware is the
    # physical store's disk.
    hw_disk = whole_disk(vol.get('apfs_physical_store')) or whole_disk(dev_id)

    if hw_disk and (out['device_model'] is None or out['is_ssd'] is None
                    or not out['smart_status'] or not serial):
        praw = _run(['diskutil', 'info', hw_disk], timeout=10)
        if praw:
            par = parse_diskutil_info(praw.decode('utf-8', 'replace'))
            if out['device_model'] is None:
                out['device_model'] = par.get('device_model')
            if out['is_ssd'] is None:
                out['is_ssd'] = par.get('is_ssd')
            if not out['smart_status']:
                out['smart_status'] = par.get('smart_status')
            if not out['protocol']:
                out['protocol'] = par.get('protocol')
            serial = serial or par.get('serial')

    if not serial and hw_disk:
        usb = usb_serials().get(hw_disk)
        if usb:
            serial = usb.get('serial')
            if not out['device_model']:
                out['device_model'] = usb.get('product')

    out['serial_number'] = serial or None
    out['serial_alt'] = decode_hex_serial(serial) if serial else None
    out['hardware_id'] = serial or None

    if out.get('used_bytes') is None or out.get('total_bytes') is None:
        try:
            usage = shutil.disk_usage(mount_path)
            if out.get('total_bytes') is None:
                out['total_bytes'] = usage.total
            if out.get('used_bytes') is None:
                out['used_bytes'] = usage.used
        except OSError:
            pass
    return out


def detect_volumes(volumes_dir=None, extra_paths=None):
    """List what could be offered for indexing right now.

    * every directory under /Volumes that is not a system volume and does not
      resolve to '/' (the 'Macintosh HD' symlink to the boot volume)
    * every existing extra path (e.g. a cloud folder named in DIT_EXTRA_PATHS) as a
      'folder' entry, identified by its path (no diskutil: a folder inside a
      cloud mount has no hardware of its own).

    Returns a list of dicts: name, mount_path, kind ('volume'|'folder') plus
    get_disk_info() keys for volumes.
    """
    if volumes_dir is None:
        volumes_dir = os.environ.get('DIT_VOLUMES') or ('/Volumes' if not sysguard.test_mode() else sysguard.private_volumes_default())      # test mode: never the real /Volumes
    if extra_paths is None:
        extra_paths = DEFAULT_EXTRA_PATHS
    found = []
    try:
        names = sorted(os.listdir(volumes_dir))
    except OSError:
        names = []
    for vol in names:
        if is_system_volume(vol) or vol.startswith('.') or sysguard.hidden_name(volumes_dir, vol):
            continue
        mount_path = os.path.join(volumes_dir, vol)
        try:
            if os.path.realpath(mount_path) == '/' or not os.path.isdir(mount_path):
                continue
        except OSError:
            continue
        info = get_disk_info(mount_path)
        found.append({'name': vol, 'mount_path': mount_path,
                      'kind': 'volume', **info})
    for name, path in extra_paths:
        if os.path.isdir(path):
            found.append({'name': name, 'mount_path': path, 'kind': 'folder',
                          'filesystem': 'cloud folder (File Provider)',
                          'device_model': None, 'serial_number': None,
                          'serial_alt': None, 'hardware_id': None,
                          'volume_uuid': None, 'total_bytes': None,
                          'used_bytes': None, 'is_ssd': None})
    return found


def match_identity(existing_rows, d, detected_all, claimed=()):
    """Pick the existing `drives` row that is the same physical thing as the
    detected entry `d`, or None.

    Order: folder by path; hardware_id; volume_uuid; volume name. A name
    match is refused when the stored row carries a different hardware_id
    (two different "Untitled" disks must not merge).
    `existing_rows`: iterable of dict-like rows (id, name, mount_path, kind,
    hardware_id, volume_uuid). `claimed`: row ids already matched this pass.
    """
    rows = [r for r in existing_rows if r['id'] not in claimed]

    if d.get('kind') == 'folder':
        for r in rows:
            if r['mount_path'] == d['mount_path']:
                return r
        return None

    hw = d.get('hardware_id')
    if hw:
        cands = [r for r in rows if r['hardware_id'] == hw]
        shared = [x for x in detected_all
                  if x.get('hardware_id') == hw and x is not d]
        if cands:
            if not shared and len(cands) == 1:
                return cands[0]
            # several volumes share this physical disk: disambiguate
            u = d.get('volume_uuid')
            for r in cands:
                if u and r['volume_uuid'] == u:
                    return r
            for r in cands:
                if r['name'] == d['name']:
                    return r
            if not shared:
                return cands[0]

    u = d.get('volume_uuid')
    if u:
        for r in rows:
            if r['volume_uuid'] == u and r['kind'] != 'folder':
                return r

    for r in rows:
        if r['name'] == d['name'] and r['kind'] != 'folder':
            if hw and r['hardware_id'] and r['hardware_id'] != hw:
                continue
            return r
    return None


if __name__ == '__main__':   # read-only smoke: print what would be offered
    import json
    print(json.dumps(detect_volumes(), indent=2, default=str))
