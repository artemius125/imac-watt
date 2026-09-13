"""Мост в Cocoa/Carbon через ctypes — без PyObjC (он не ставится на 10.6).

Ровно столько Objective-C, сколько нужно программе в строке меню: классы, селекторы,
objc_msgSend с типизированными сигнатурами, свой класс-делегат с методами на Python,
NSString туда-обратно, элементы окна настроек и глобальная горячая клавиша через Carbon.

Соглашение: все объекты Objective-C здесь — просто c_void_p (указатели). Память
не освобождаем: программа живёт пока висит в меню, а объектов создаётся десятки.

Всё, что здесь есть, существует в AppKit 10.6 (проверено на живом Snow Leopard).
Селекторы из более поздних систем (secondaryLabelColor, NSVisualEffectView…) не трогать —
на 10.6 это падение с «unrecognized selector».
"""
import ctypes
from ctypes import (CFUNCTYPE, POINTER, Structure, byref, c_bool, c_char_p, c_double,
                    c_int32, c_long, c_size_t, c_uint32, c_ulong, c_void_p)

objc = ctypes.CDLL('/usr/lib/libobjc.dylib')
Foundation = ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
AppKit = ctypes.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
Carbon = ctypes.CDLL('/System/Library/Frameworks/Carbon.framework/Carbon')

objc.objc_getClass.restype = c_void_p
objc.objc_getClass.argtypes = [c_char_p]
objc.sel_registerName.restype = c_void_p
objc.sel_registerName.argtypes = [c_char_p]
objc.objc_allocateClassPair.restype = c_void_p
objc.objc_allocateClassPair.argtypes = [c_void_p, c_char_p, c_size_t]
objc.objc_registerClassPair.argtypes = [c_void_p]
objc.class_addMethod.restype = c_bool
objc.class_addMethod.argtypes = [c_void_p, c_void_p, c_void_p, c_char_p]


def cls(name):
    """Класс Objective-C по имени: cls('NSMenu')."""
    c = objc.objc_getClass(name.encode())
    if not c:
        raise NameError(f'нет класса Objective-C {name}')
    return c


_sel_cache = {}


def sel(name):
    """Селектор по имени: sel('setTitle:')."""
    s = _sel_cache.get(name)
    if s is None:
        s = _sel_cache[name] = objc.sel_registerName(name.encode())
    return s


_msg_cache = {}


def send(obj, selector, *args, restype=c_void_p, argtypes=()):
    """[obj selector:args...] с явными типами аргументов.

    objc_msgSend — вариадическая заглушка, поэтому ctypes надо каждый раз говорить,
    какие типы реально передаются (иначе double уедет не в тот регистр). На одну
    сигнатуру создаём один вызываемый объект и кешируем.
    """
    key = (restype, tuple(argtypes))
    fn = _msg_cache.get(key)
    if fn is None:
        proto = CFUNCTYPE(restype, c_void_p, c_void_p, *argtypes)
        fn = _msg_cache[key] = proto(('objc_msgSend', objc))
    return fn(obj, sel(selector), *args)


def send_stret(obj, selector, restype, *args, argtypes=()):
    """Вызов, возвращающий структуру больше 16 байт (NSRect): на x86_64 это objc_msgSend_stret."""
    key = ('stret', restype, tuple(argtypes))
    fn = _msg_cache.get(key)
    if fn is None:
        proto = CFUNCTYPE(restype, c_void_p, c_void_p, *argtypes)
        fn = _msg_cache[key] = proto(('objc_msgSend_stret', objc))
    return fn(obj, sel(selector), *args)


def ns(text):
    """Python str -> NSString (autoreleased)."""
    return send(cls('NSString'), 'stringWithUTF8String:', str(text).encode('utf-8'), argtypes=[c_char_p])


def py(nsstring):
    """NSString -> Python str."""
    if not nsstring:
        return ''
    raw = send(nsstring, 'UTF8String', restype=c_char_p)
    return raw.decode('utf-8') if raw else ''


def alloc_init(name):
    return send(send(cls(name), 'alloc'), 'init')


# --- Свой класс с методами на Python -----------------------------------------------
# Cocoa зовёт target/action и делегатов по селектору. Делаем подкласс NSObject и
# вешаем на него методы вида -(void)name:(id)sender, реализованные функциями Python.

_keepalive = []   # ссылки на CFUNCTYPE-обёртки: иначе сборщик мусора уничтожит колбэк

ACTION_IMP = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)   # void (self, _cmd, sender)


def make_target(class_name, actions):
    """Создать класс с action-методами и вернуть его экземпляр.

    actions: {'openScreen:': python_callable(sender), ...}
    """
    new_cls = objc.objc_allocateClassPair(cls('NSObject'), class_name.encode(), 0)
    if not new_cls:
        raise RuntimeError(f'класс {class_name} уже зарегистрирован')
    for selector_name, fn in actions.items():
        def _wrap(fn=fn, selector_name=selector_name):
            def imp(self_, cmd_, sender):
                try:
                    fn(sender)
                except Exception:          # исключение внутри колбэка Cocoa = падение всего
                    import logging, traceback
                    logging.getLogger().error('ошибка в обработчике %s\n%s', selector_name, traceback.format_exc())
            return ACTION_IMP(imp)
        imp = _wrap()
        _keepalive.append(imp)
        objc.class_addMethod(new_cls, sel(selector_name), imp, b'v@:@')
    objc.objc_registerClassPair(new_cls)
    return alloc_init(class_name)


def call_on_main(target, selector_name, wait=False):
    """Выполнить action-метод target'а в главном потоке (из фонового)."""
    send(target, 'performSelectorOnMainThread:withObject:waitUntilDone:',
         sel(selector_name), None, bool(wait), argtypes=[c_void_p, c_void_p, c_bool])


# --- Меню -----------------------------------------------------------------------------
NSCommandKeyMask = 1 << 20
NSAlternateKeyMask = 1 << 19
NSControlKeyMask = 1 << 18
NSShiftKeyMask = 1 << 17


def menu_item(title, action=None, target=None, key='', mask=0, enabled=True, indent=0):
    item = send(send(cls('NSMenuItem'), 'alloc'), 'initWithTitle:action:keyEquivalent:',
                ns(title), sel(action) if action else None, ns(key),
                argtypes=[c_void_p, c_void_p, c_void_p])
    if target is not None:
        send(item, 'setTarget:', target, argtypes=[c_void_p])
    if mask:
        send(item, 'setKeyEquivalentModifierMask:', mask, argtypes=[c_ulong])
    if indent:
        send(item, 'setIndentationLevel:', int(indent), argtypes=[c_long])
    send(item, 'setEnabled:', enabled, argtypes=[c_bool])
    return item


def separator():
    return send(cls('NSMenuItem'), 'separatorItem')


def set_title(item, title):
    send(item, 'setTitle:', ns(title), argtypes=[c_void_p])


def set_checked(item, on):
    send(item, 'setState:', 1 if on else 0, argtypes=[c_long])


def set_enabled(item, on):
    send(item, 'setEnabled:', bool(on), argtypes=[c_bool])


def set_hidden(item, on):
    send(item, 'setHidden:', bool(on), argtypes=[c_bool])


def set_item_image(item, image):
    send(item, 'setImage:', image, argtypes=[c_void_p])


def new_menu():
    menu = alloc_init('NSMenu')
    # Состояния пунктов ставим сами, иначе Cocoa будет спрашивать validateMenuItem:
    send(menu, 'setAutoenablesItems:', False, argtypes=[c_bool])
    return menu


def add(menu, item):
    send(menu, 'addItem:', item, argtypes=[c_void_p])
    return item


# --- Атрибутированный текст (шрифт, цвет) -------------------------------------------------
def _attr_name(symbol):
    return c_void_p.in_dll(AppKit, symbol).value


def attributed(text, font=None, color=None, baseline=None):
    """NSAttributedString с шрифтом/цветом — для заголовка в строке меню и пунктов меню."""
    d = alloc_init('NSMutableDictionary')
    if font is not None:
        send(d, 'setObject:forKey:', font, _attr_name('NSFontAttributeName'), argtypes=[c_void_p, c_void_p])
    if color is not None:
        send(d, 'setObject:forKey:', color, _attr_name('NSForegroundColorAttributeName'), argtypes=[c_void_p, c_void_p])
    if baseline is not None:
        num = send(cls('NSNumber'), 'numberWithDouble:', float(baseline), argtypes=[c_double])
        send(d, 'setObject:forKey:', num, _attr_name('NSBaselineOffsetAttributeName'), argtypes=[c_void_p, c_void_p])
    return send(send(cls('NSAttributedString'), 'alloc'), 'initWithString:attributes:', ns(text), d,
                argtypes=[c_void_p, c_void_p])


def font(size, bold=False, name=None):
    if name:
        f = send(cls('NSFont'), 'fontWithName:size:', ns(name), float(size), argtypes=[c_void_p, c_double])
        if f:
            return f
    return send(cls('NSFont'), 'boldSystemFontOfSize:' if bold else 'systemFontOfSize:', float(size), argtypes=[c_double])


def menu_font(size=14.0, bold=False):
    return send(cls('NSFont'), 'menuFontOfSize:' if not bold else 'boldSystemFontOfSize:', float(size), argtypes=[c_double])


def color(name):
    """Именованные цвета NSColor 10.6: 'grayColor', 'blackColor', 'disabledControlTextColor'…"""
    return send(cls('NSColor'), name)


def rgb(r, g, b, a=1.0):
    return send(cls('NSColor'), 'colorWithCalibratedRed:green:blue:alpha:', float(r), float(g), float(b), float(a),
                argtypes=[c_double, c_double, c_double, c_double])


def set_attributed_title(item, attr):
    send(item, 'setAttributedTitle:', attr, argtypes=[c_void_p])


# --- Строка меню -----------------------------------------------------------------------
def image_from_file(path):
    return send(send(cls('NSImage'), 'alloc'), 'initWithContentsOfFile:', ns(path), argtypes=[c_void_p])


def status_item(image, alt_image, menu):
    bar = send(cls('NSStatusBar'), 'systemStatusBar')
    item = send(bar, 'statusItemWithLength:', -1.0, argtypes=[c_double])   # NSVariableStatusItemLength
    send(item, 'retain')
    if image is not None:
        send(item, 'setImage:', image, argtypes=[c_void_p])
    if alt_image is not None:
        send(item, 'setAlternateImage:', alt_image, argtypes=[c_void_p])   # белая версия на синей подсветке
    send(item, 'setHighlightMode:', True, argtypes=[c_bool])
    send(item, 'setMenu:', menu, argtypes=[c_void_p])
    return item


def remove_status_item(item):
    """Снять элемент из строки меню. Обязательно перед выходом: иначе SystemUIServer на 10.6 может
    оставить на его месте пустой промежуток (а иногда и старую картинку) до перерисовки строки."""
    send(send(cls('NSStatusBar'), 'systemStatusBar'), 'removeStatusItem:', item, argtypes=[c_void_p])


def set_status_image(item, image):
    send(item, 'setImage:', image, argtypes=[c_void_p])


def set_status_title(item, attr_or_text):
    if isinstance(attr_or_text, str):
        send(item, 'setTitle:', ns(attr_or_text), argtypes=[c_void_p])
    else:
        send(item, 'setAttributedTitle:', attr_or_text, argtypes=[c_void_p])


def popup_status_menu(item, menu):
    """Раскрыть меню значка программно — для снимков экрана при отладке."""
    send(item, 'popUpStatusItemMenu:', menu, argtypes=[c_void_p])


def cancel_menu(menu):
    send(menu, 'cancelTracking')


# --- Приложение, таймер ---------------------------------------------------------------
def application():
    app = send(cls('NSApplication'), 'sharedApplication')
    # NSApplicationActivationPolicyAccessory: без Dock и без переключения ⌘Tab
    send(app, 'setActivationPolicy:', 1, argtypes=[c_long])
    return app


def timer(interval, target, selector_name):
    return send(cls('NSTimer'), 'scheduledTimerWithTimeInterval:target:selector:userInfo:repeats:',
                float(interval), target, sel(selector_name), None, True,
                argtypes=[c_double, c_void_p, c_void_p, c_void_p, c_bool])


def run(app):
    send(app, 'run')


def terminate(app):
    send(app, 'terminate:', None, argtypes=[c_void_p])


# --- Запущенные программы (NSRunningApplication, 10.6+) --------------------------------
def running_app(bundle_id):
    ws = send(cls('NSWorkspace'), 'sharedWorkspace')
    apps = send(ws, 'runningApplications')
    n = send(apps, 'count', restype=c_ulong)
    for i in range(n):
        a = send(apps, 'objectAtIndex:', i, argtypes=[c_ulong])
        if py(send(a, 'bundleIdentifier')) == bundle_id:
            return a
    return None


def app_activate(a):
    # NSApplicationActivateIgnoringOtherApps = 1 << 1
    return send(a, 'activateWithOptions:', 2, argtypes=[c_ulong], restype=c_bool)


# --- Глобальная горячая клавиша (Carbon Event Manager) --------------------------------
class EventHotKeyID(Structure):
    _fields_ = [('signature', c_uint32), ('id', c_uint32)]


class EventTypeSpec(Structure):
    _fields_ = [('eventClass', c_uint32), ('eventKind', c_uint32)]


HOTKEY_HANDLER = CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
Carbon.GetApplicationEventTarget.restype = c_void_p
Carbon.InstallEventHandler.argtypes = [c_void_p, c_void_p, c_ulong, POINTER(EventTypeSpec), c_void_p, c_void_p]
Carbon.InstallEventHandler.restype = c_int32
Carbon.RegisterEventHotKey.argtypes = [c_uint32, c_uint32, EventHotKeyID, c_void_p, c_uint32, POINTER(c_void_p)]
Carbon.RegisterEventHotKey.restype = c_int32
Carbon.UnregisterEventHotKey.argtypes = [c_void_p]
Carbon.UnregisterEventHotKey.restype = c_int32

CMD, SHIFT, OPTION, CONTROL = 0x100, 0x200, 0x800, 0x1000   # маски модификаторов Carbon
K_EVENT_CLASS_KEYBOARD = 0x6B657962   # 'keyb'
K_EVENT_HOT_KEY_PRESSED = 5

_hotkey_handler_installed = False
_hotkey_callback = [None]


def register_hotkey(keycode, modifiers, callback):
    """Глобальная комбинация клавиш; callback() зовётся в главном потоке.
    Возвращает ссылку для unregister_hotkey(). Обработчик событий ставится один раз."""
    global _hotkey_handler_installed
    _hotkey_callback[0] = callback
    if not _hotkey_handler_installed:
        def handler(next_handler, event, user_data):
            try:
                if _hotkey_callback[0]:
                    _hotkey_callback[0]()
            except Exception:
                import logging, traceback
                logging.getLogger().error('ошибка в горячей клавише\n%s', traceback.format_exc())
            return 0   # noErr
        upp = HOTKEY_HANDLER(handler)
        _keepalive.append(upp)
        spec = EventTypeSpec(K_EVENT_CLASS_KEYBOARD, K_EVENT_HOT_KEY_PRESSED)
        err = Carbon.InstallEventHandler(Carbon.GetApplicationEventTarget(), upp, 1, byref(spec), None, None)
        if err:
            raise OSError(f'InstallEventHandler: {err}')
        _hotkey_handler_installed = True
    ref = c_void_p()
    err = Carbon.RegisterEventHotKey(keycode, modifiers, EventHotKeyID(0x4D494E54, 1),
                                     Carbon.GetApplicationEventTarget(), 0, byref(ref))   # 'MINT'
    if err:
        raise OSError(f'RegisterEventHotKey: {err}')
    return ref


def unregister_hotkey(ref):
    if ref is not None and ref.value:
        Carbon.UnregisterEventHotKey(ref)


# =============================================================================
# Графические окна и элементы управления (окно настроек).
# Координаты AppKit — от левого-нижнего угла: чем больше y, тем выше на экране.
# Размеры — по Apple HIG для Snow Leopard: обычный размер элементов (13 pt Lucida Grande),
# текстовое поле 22 pt, кнопка 32 pt (видимая часть 20), флажок 18 pt, ползунок 21 pt.
# =============================================================================

class NSPoint(Structure):
    _fields_ = [('x', c_double), ('y', c_double)]


class NSSize(Structure):
    _fields_ = [('width', c_double), ('height', c_double)]


class NSRect(Structure):
    _fields_ = [('origin', NSPoint), ('size', NSSize)]


def rect(x, y, w, h):
    return NSRect(NSPoint(x, y), NSSize(w, h))


NSTitledWindowMask = 1
NSClosableWindowMask = 2
NSMiniaturizableWindowMask = 4


def make_window(title, w, h, miniaturizable=True):
    mask = NSTitledWindowMask | NSClosableWindowMask | (NSMiniaturizableWindowMask if miniaturizable else 0)
    win = send(send(cls('NSWindow'), 'alloc'), 'initWithContentRect:styleMask:backing:defer:',
               rect(0, 0, w, h), mask, 2, False, argtypes=[NSRect, c_ulong, c_ulong, c_bool])
    send(win, 'setTitle:', ns(title), argtypes=[c_void_p])
    send(win, 'center')
    send(win, 'setReleasedWhenClosed:', False, argtypes=[c_bool])
    return win


def content_view(win):
    return send(win, 'contentView')


def add_subview(view, sub):
    send(view, 'addSubview:', sub, argtypes=[c_void_p])
    return sub


def show_window(win):
    app = send(cls('NSApplication'), 'sharedApplication')
    send(app, 'activateIgnoringOtherApps:', True, argtypes=[c_bool])
    send(win, 'makeKeyAndOrderFront:', None, argtypes=[c_void_p])


def close_window(win):
    send(win, 'orderOut:', None, argtypes=[c_void_p])


def window_visible(win):
    return send(win, 'isVisible', restype=c_bool)


def make_view(x, y, w, h):
    return send(send(cls('NSView'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])


NSLeftTextAlignment, NSRightTextAlignment, NSCenterTextAlignment = 0, 1, 2


def make_label(text, x, y, w, h, bold=False, small=False, align=NSLeftTextAlignment, gray=False):
    f = send(send(cls('NSTextField'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(f, 'setStringValue:', ns(text), argtypes=[c_void_p])
    send(f, 'setBezeled:', False, argtypes=[c_bool])
    send(f, 'setDrawsBackground:', False, argtypes=[c_bool])
    send(f, 'setEditable:', False, argtypes=[c_bool])
    send(f, 'setSelectable:', False, argtypes=[c_bool])
    size = 11.0 if small else 13.0
    send(f, 'setFont:', font(size, bold), argtypes=[c_void_p])
    send(f, 'setAlignment:', align, argtypes=[c_ulong])
    if gray:
        # secondaryLabelColor — это 10.10+, на 10.6 нет; disabledControlTextColor есть всегда
        send(f, 'setTextColor:', color('disabledControlTextColor'), argtypes=[c_void_p])
    return f


def set_label(f, text):
    send(f, 'setStringValue:', ns(text), argtypes=[c_void_p])


def make_field(value, x, y, w, h=22, secure=False, target=None, action=None, placeholder=None):
    """Текстовое поле. Если задан action — он вызывается при Enter и при уходе фокуса из поля."""
    klass = 'NSSecureTextField' if secure else 'NSTextField'
    f = send(send(cls(klass), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(f, 'setStringValue:', ns(value), argtypes=[c_void_p])
    send(f, 'setFont:', font(13.0), argtypes=[c_void_p])
    if placeholder:
        send(send(f, 'cell'), 'setPlaceholderString:', ns(placeholder), argtypes=[c_void_p])
    if target is not None and action:
        send(f, 'setTarget:', target, argtypes=[c_void_p])
        send(f, 'setAction:', sel(action), argtypes=[c_void_p])
        send(send(f, 'cell'), 'setSendsActionOnEndEditing:', True, argtypes=[c_bool])
    return f


def field_text(f):
    return py(send(f, 'stringValue'))


def set_field_text(f, text):
    send(f, 'setStringValue:', ns(text), argtypes=[c_void_p])


def make_checkbox(title, x, y, w, h, target, action):
    b = send(send(cls('NSButton'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(b, 'setButtonType:', 3, argtypes=[c_ulong])   # NSSwitchButton
    send(b, 'setTitle:', ns(title), argtypes=[c_void_p])
    send(b, 'setFont:', font(13.0), argtypes=[c_void_p])
    send(b, 'setTarget:', target, argtypes=[c_void_p])
    send(b, 'setAction:', sel(action), argtypes=[c_void_p])
    return b


def checkbox_on(b):
    return send(b, 'state', restype=c_long) == 1


def set_checkbox(b, on):
    send(b, 'setState:', 1 if on else 0, argtypes=[c_long])


def set_enabled_view(v, on):
    send(v, 'setEnabled:', bool(on), argtypes=[c_bool])


def make_push(title, x, y, w, h, target, action, default=False, small=False):
    b = send(send(cls('NSButton'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(b, 'setBezelStyle:', 1, argtypes=[c_ulong])   # NSRoundedBezelStyle
    send(b, 'setButtonType:', 0, argtypes=[c_ulong])   # momentary push
    send(b, 'setTitle:', ns(title), argtypes=[c_void_p])
    if small:
        send(send(b, 'cell'), 'setControlSize:', 1, argtypes=[c_ulong])   # NSSmallControlSize
        send(b, 'setFont:', font(11.0), argtypes=[c_void_p])
    else:
        send(b, 'setFont:', font(13.0), argtypes=[c_void_p])
    send(b, 'setTarget:', target, argtypes=[c_void_p])
    send(b, 'setAction:', sel(action), argtypes=[c_void_p])
    if default:
        send(b, 'setKeyEquivalent:', ns('\r'), argtypes=[c_void_p])
    return b


def make_slider(mn, mx, val, x, y, w, h, target, action, ticks=0, ticks_only=False):
    sl = send(send(cls('NSSlider'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(sl, 'setMinValue:', float(mn), argtypes=[c_double])
    send(sl, 'setMaxValue:', float(mx), argtypes=[c_double])
    send(sl, 'setDoubleValue:', float(val), argtypes=[c_double])
    send(sl, 'setContinuous:', True, argtypes=[c_bool])
    if ticks:
        send(sl, 'setNumberOfTickMarks:', int(ticks), argtypes=[c_long])
        send(sl, 'setAllowsTickMarkValuesOnly:', bool(ticks_only), argtypes=[c_bool])
    send(sl, 'setTarget:', target, argtypes=[c_void_p])
    send(sl, 'setAction:', sel(action), argtypes=[c_void_p])
    return sl


def slider_value(sl):
    return send(sl, 'doubleValue', restype=c_double)


def set_slider_value(sl, v):
    send(sl, 'setDoubleValue:', float(v), argtypes=[c_double])


def make_popup(items, x, y, w, h, target, action):
    p = send(send(cls('NSPopUpButton'), 'alloc'), 'initWithFrame:pullsDown:', rect(x, y, w, h), False,
             argtypes=[NSRect, c_bool])
    for it in items:
        send(p, 'addItemWithTitle:', ns(it), argtypes=[c_void_p])
    send(p, 'setFont:', font(13.0), argtypes=[c_void_p])
    send(p, 'setTarget:', target, argtypes=[c_void_p])
    send(p, 'setAction:', sel(action), argtypes=[c_void_p])
    return p


def popup_index(p):
    return send(p, 'indexOfSelectedItem', restype=c_long)


def set_popup_index(p, i):
    send(p, 'selectItemAtIndex:', int(i), argtypes=[c_long])


def make_separator(x, y, w):
    """Горизонтальная линия-разделитель (NSBox типа separator), как в панелях Системных настроек."""
    b = send(send(cls('NSBox'), 'alloc'), 'initWithFrame:', rect(x, y, w, 1), argtypes=[NSRect])
    send(b, 'setBoxType:', 2, argtypes=[c_ulong])   # NSBoxSeparator
    return b


def make_box(title, x, y, w, h):
    b = send(send(cls('NSBox'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(b, 'setTitle:', ns(title), argtypes=[c_void_p])
    send(b, 'setTitlePosition:', 2, argtypes=[c_ulong])   # NSAtTop
    send(b, 'setTitleFont:', font(11.0), argtypes=[c_void_p])
    return b


def make_tabview(x, y, w, h):
    tv = send(send(cls('NSTabView'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(tv, 'setFont:', font(13.0), argtypes=[c_void_p])
    return tv


def add_tab(tv, label):
    """Добавить вкладку; вернуть её view, куда класть элементы (координаты от нижнего-левого угла вкладки)."""
    item = send(send(cls('NSTabViewItem'), 'alloc'), 'initWithIdentifier:', ns(label), argtypes=[c_void_p])
    send(item, 'setLabel:', ns(label), argtypes=[c_void_p])
    r = send_stret(tv, 'contentRect', NSRect)
    view = make_view(0, 0, r.size.width, r.size.height)
    send(item, 'setView:', view, argtypes=[c_void_p])
    send(tv, 'addTabViewItem:', item, argtypes=[c_void_p])
    return view, (r.size.width, r.size.height)


def make_image_view(image, x, y, w, h):
    v = send(send(cls('NSImageView'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(v, 'setImage:', image, argtypes=[c_void_p])
    send(v, 'setImageScaling:', 3, argtypes=[c_ulong])   # NSImageScaleProportionallyUpOrDown
    return v


def app_icon():
    app = send(cls('NSApplication'), 'sharedApplication')
    return send(app, 'applicationIconImage')


def make_progress(x, y, w, h):
    """Индикатор «идёт работа» (бесконечный, маленький)."""
    p = send(send(cls('NSProgressIndicator'), 'alloc'), 'initWithFrame:', rect(x, y, w, h), argtypes=[NSRect])
    send(p, 'setStyle:', 1, argtypes=[c_ulong])   # NSProgressIndicatorSpinningStyle
    send(p, 'setControlSize:', 1, argtypes=[c_ulong])   # small
    send(p, 'setDisplayedWhenStopped:', False, argtypes=[c_bool])
    return p


def progress_run(p, on):
    send(p, 'startAnimation:' if on else 'stopAnimation:', None, argtypes=[c_void_p])
