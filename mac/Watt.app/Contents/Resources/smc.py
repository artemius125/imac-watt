"""Датчики мощности iMac через AppleSMC (IOKit), без компиляции — ctypes.

SMC (System Management Controller) отдаёт ключи по 4 символа. Мощность на iMac11,2 (Mid-2010):
    PDTR — суммарная мощность по постоянному току после блока питания (DC In Total Rail), Вт
    PCTR — процессор (пакет), Вт        PG0R — видеокарта, Вт
    PC0C, PCVR, PC8R — линии процессора; PZ0E/PZ2E — оценки зон.
На других маках имена отличаются; в POWER_KEYS перечислены известные варианты по порядку предпочтения.
Типы значений: sp96/sp78/sp4b… — знаковая фиксированная точка (целых.дробных бит), flt — float32.

Мерится мощность ПОСЛЕ блока питания. Из розетки iMac берёт больше на потери в БП (~10–15 %);
для этого в настройках есть «КПД блока питания».
"""
import ctypes
import struct
from ctypes import POINTER, Structure, byref, c_int, c_size_t, c_uint8, c_uint16, c_uint32, c_void_p

POWER_KEYS = {
    'system': ('PDTR', 'PSTR', 'PDSR', 'PPBR'),      # весь компьютер
    'cpu': ('PCTR', 'PCPC', 'PC0R', 'PCPT'),
    'gpu': ('PG0R', 'PGTR', 'PCGC'),
}


class _Vers(Structure):
    _fields_ = [('major', c_uint8), ('minor', c_uint8), ('build', c_uint8), ('reserved', c_uint8), ('release', c_uint16)]


class _PLimit(Structure):
    _fields_ = [('version', c_uint16), ('length', c_uint16), ('cpuPLimit', c_uint32), ('gpuPLimit', c_uint32), ('memPLimit', c_uint32)]


class _KeyInfo(Structure):
    _fields_ = [('dataSize', c_uint32), ('dataType', c_uint32), ('dataAttributes', c_uint8)]


class _KeyData(Structure):
    _fields_ = [('key', c_uint32), ('vers', _Vers), ('pLimitData', _PLimit), ('keyInfo', _KeyInfo),
                ('result', c_uint8), ('status', c_uint8), ('data8', c_uint8), ('data32', c_uint32), ('bytes', c_uint8 * 32)]


K_READ_KEYINFO, K_READ_BYTES, K_READ_INDEX = 9, 5, 8


def _k2u(s):
    return struct.unpack('>I', s.encode('latin1'))[0]


def _u2k(u):
    return struct.pack('>I', u).decode('latin1')


def decode(typ, b):
    """Байты SMC -> число (или None, если тип неизвестен)."""
    try:
        if typ == 'flt ':
            return struct.unpack('<f', b[:4])[0]
        if typ in ('ui8 ', 'ui16', 'ui32'):
            return int.from_bytes(b, 'big')
        if typ in ('si8 ', 'si16'):
            return int.from_bytes(b, 'big', signed=True)
        if len(typ) == 4 and typ[0] in 'sf' and typ[1] == 'p' and len(b) == 2:
            frac = int(typ[3], 16)
            v = struct.unpack('>h' if typ[0] == 's' else '>H', b)[0]
            return v / float(1 << frac)
    except (struct.error, ValueError):
        return None
    return None


class SMC:
    def __init__(self):
        self.iokit = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
        io = self.iokit
        io.IOServiceMatching.restype = c_void_p
        io.IOServiceMatching.argtypes = [ctypes.c_char_p]
        io.IOServiceGetMatchingService.restype = c_uint32
        io.IOServiceGetMatchingService.argtypes = [c_uint32, c_void_p]
        io.IOServiceOpen.argtypes = [c_uint32, c_uint32, c_uint32, POINTER(c_uint32)]
        io.IOServiceOpen.restype = c_int
        io.IOServiceClose.argtypes = [c_uint32]
        io.IOConnectCallStructMethod.restype = c_int
        io.IOConnectCallStructMethod.argtypes = [c_uint32, c_uint32, c_void_p, c_size_t, c_void_p, POINTER(c_size_t)]
        libc = ctypes.CDLL('/usr/lib/libSystem.dylib')
        task = c_uint32.in_dll(libc, 'mach_task_self_').value
        svc = io.IOServiceGetMatchingService(0, io.IOServiceMatching(b'AppleSMC'))
        if not svc:
            raise OSError('AppleSMC не найден в IORegistry')
        self.conn = c_uint32()
        r = io.IOServiceOpen(svc, task, 0, byref(self.conn))
        if r:
            raise OSError('IOServiceOpen(AppleSMC): 0x%x' % (r & 0xffffffff))
        self._info = {}

    def _call(self, inp):
        out = _KeyData()
        n = c_size_t(ctypes.sizeof(out))
        r = self.iokit.IOConnectCallStructMethod(self.conn, 2, byref(inp), ctypes.sizeof(inp), byref(out), byref(n))
        if r:
            raise OSError('IOConnectCallStructMethod: 0x%x' % (r & 0xffffffff))
        return out

    def info(self, key):
        """(тип, размер) ключа или None, если ключа нет. Кешируется."""
        if key in self._info:
            return self._info[key]
        i = _KeyData()
        i.key = _k2u(key)
        i.data8 = K_READ_KEYINFO
        o = self._call(i)
        res = None if o.result else (_u2k(o.keyInfo.dataType), o.keyInfo.dataSize)
        self._info[key] = res
        return res

    def read_raw(self, key):
        inf = self.info(key)
        if not inf:
            return None
        typ, size = inf
        i = _KeyData()
        i.key = _k2u(key)
        i.keyInfo.dataSize = size
        i.data8 = K_READ_BYTES
        o = self._call(i)
        if o.result:
            return None
        return typ, bytes(o.bytes[:size])

    def read(self, key):
        r = self.read_raw(key)
        return None if r is None else decode(*r)

    def keys(self):
        """Все ключи SMC (для диагностики)."""
        n = int(self.read('#KEY') or 0)
        out = []
        for idx in range(n):
            i = _KeyData()
            i.data8 = K_READ_INDEX
            i.data32 = idx
            out.append(_u2k(self._call(i).key))
        return out

    def find_power_keys(self):
        """Какие из известных ключей мощности есть на этом маке: {'system': 'PDTR', ...}."""
        found = {}
        for role, cands in POWER_KEYS.items():
            for k in cands:
                if self.info(k):
                    found[role] = k
                    break
        return found

    def power(self, keys):
        """Ватты по ролям: {'system': 48.3, 'cpu': 8.9, 'gpu': 7.0}; отсутствующие — нет в словаре."""
        out = {}
        for role, k in keys.items():
            v = self.read(k)
            if v is not None and v >= 0:
                out[role] = float(v)
        return out


if __name__ == '__main__':   # диагностика: python3.12 smc.py
    s = SMC()
    print('ключи мощности:', s.find_power_keys())
    for k in sorted(s.keys()):
        if k[0] in 'PVI':
            r = s.read_raw(k)
            if r:
                print(k, r[0], r[1].hex(), decode(*r))
