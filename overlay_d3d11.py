"""Persistent RGBA textures for the keyboard's SteamVR layers on Windows."""

import ctypes as ct
from uuid import UUID

import openvr


_Ptr = ct.c_void_p
_UInt = ct.c_uint32
_Result = ct.c_int32
_SDK_VERSION = 7
_RGBA8_UNORM = 28
_BIND_SHADER_RESOURCE = 0x08
_BIND_RENDER_TARGET = 0x20


class _TextureDesc(ct.Structure):
    # D3D11_TEXTURE2D_DESC, including the two UINTs of DXGI_SAMPLE_DESC.
    _fields_ = [(field, _UInt) for field in (
        "width", "height", "mips", "array_size", "format", "samples", "quality",
        "usage", "bind", "cpu_access", "misc")]


def _method(obj, slot, result, *args):
    # Vtable slots from the Windows SDK's dxgi.h and d3d11.h (base interfaces).
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_Ptr))).contents
    return ct.WINFUNCTYPE(result, _Ptr, *args)(table[slot])


def _release(obj):
    if obj:
        _method(obj, 2, _UInt)(obj)
        obj.value = None


def _check(result, operation):
    if result < 0:
        raise OSError(f"{operation} failed (0x{result & 0xffffffff:08x})")


def _create_device(index, device, context):
    if not hasattr(ct, "WinDLL") or index < 0:
        raise OSError("SteamVR did not provide a D3D11 adapter")
    factory, adapter = _Ptr(), _Ptr()
    iid = UUID("7b7166ec-21c7-44ae-b21a-c9ae321ae369").bytes_le  # IDXGIFactory
    create_factory = ct.WinDLL("dxgi").CreateDXGIFactory
    create_factory.argtypes = [_Ptr, ct.POINTER(_Ptr)]
    create_factory.restype = _Result
    create_device = ct.WinDLL("d3d11").D3D11CreateDevice
    create_device.argtypes = [_Ptr, _UInt, _Ptr, _UInt, _Ptr, _UInt, _UInt,
                              ct.POINTER(_Ptr), _Ptr, ct.POINTER(_Ptr)]
    create_device.restype = _Result
    try:
        _check(create_factory(iid, ct.byref(factory)), "CreateDXGIFactory")
        enum = _method(factory, 7, _Result, _UInt, ct.POINTER(_Ptr))
        _check(enum(factory, index, ct.byref(adapter)), "EnumAdapters")
        _check(create_device(adapter, 0, None, 0, None, 0, _SDK_VERSION,
                             ct.byref(device), None, ct.byref(context)), "D3D11CreateDevice")
    finally:
        _release(adapter)
        _release(factory)


class D3D11Textures:
    """One device for the render thread and one fixed-size texture per overlay."""

    def __init__(self, adapter_index):
        self.device, self.context = _Ptr(), _Ptr()
        self.textures = {}
        try:
            _create_device(adapter_index, self.device, self.context)
            self._create = _method(self.device, 5, _Result, ct.POINTER(_TextureDesc),
                                   _Ptr, ct.POINTER(_Ptr))
            self._update = _method(self.context, 48, None, _Ptr, _UInt, _Ptr, _Ptr, _UInt, _UInt)
            self._flush = _method(self.context, 111, None)
            self._removed = _method(self.device, 39, _Result)
        except Exception:
            self.close()
            raise

    def submit(self, api, handle, rgba, width, height):
        if not self.device or min(width, height) <= 0 or ct.sizeof(rgba) < width * height * 4:
            raise ValueError("Invalid RGBA texture buffer or closed device")
        if handle not in self.textures:
            desc = _TextureDesc(width, height, 1, 1, _RGBA8_UNORM, 1, 0, 0,
                                _BIND_SHADER_RESOURCE | _BIND_RENDER_TARGET, 0, 0)
            ptr = _Ptr()
            _check(self._create(self.device, ct.byref(desc), None, ct.byref(ptr)), "CreateTexture2D")
            self.textures[handle] = (ptr, width, height)
        ptr, w, h = self.textures[handle]
        if (width, height) != (w, h):
            raise ValueError("Overlay texture dimensions changed")
        self._update(self.context, ptr, 0, None, rgba, width * 4, 0)
        self._flush(self.context)
        _check(self._removed(self.device), "D3D11 device")
        texture = openvr.Texture_t(ptr, openvr.TextureType_DirectX, openvr.ColorSpace_Gamma)
        api.setOverlayTexture(handle, texture)

    def close(self):
        for ptr, _, _ in self.textures.values():
            _release(ptr)
        self.textures.clear()
        _release(self.context)
        _release(self.device)
