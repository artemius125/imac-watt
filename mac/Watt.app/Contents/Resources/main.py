"""Watt — энергопотребление iMac в строке меню.

Как iStat: вся информация в строке меню и в выпадающем меню, окон нет — кроме настроек.
Раз в несколько секунд читаем датчики SMC (smc.py): мощность всего компьютера, процессора,
видеокарты. Мощность интегрируем в энергию (кВт·ч) по дням и считаем стоимость по цене кВт·ч
из настроек. Данные — ~/Library/Application Support/Watt/, журнал — ~/Library/Logs/Watt.log.
"""
import datetime
import json
import logging
import logging.handlers
import os
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cocoa   # noqa: E402
import smc     # noqa: E402

APP, VERSION = 'Watt', '1.0'
APP_SUPPORT = os.path.expanduser('~/Library/Application Support/Watt')
CONFIG_PATH = os.path.join(APP_SUPPORT, 'config.json')
DATA_PATH = os.path.join(APP_SUPPORT, 'energy.json')
LOG_PATH = os.path.expanduser('~/Library/Logs/Watt.log')
LAUNCH_AGENT = os.path.expanduser('~/Library/LaunchAgents/ru.artem.watt.plist')
log = logging.getLogger('watt')

DEFAULTS = {
    'price': 0.0,             # цена 1 кВт·ч в валюте ниже; 0 — стоимость не считать
    'currency': '₽',
    'psu_efficiency': 100,    # %: 100 — показывать мощность как есть (после блока питания);
                              # 85–90 — оценка потребления из розетки с учётом потерь в БП
    'interval': 2,            # секунд между опросами SMC
    'menubar': 0,             # что в строке меню: 0 — ватты, 1 — стоимость в час, 2 — и то и другое
}
MONTHS = ['янв.', 'февр.', 'марта', 'апр.', 'мая', 'июня', 'июля', 'авг.', 'сент.', 'окт.', 'нояб.', 'дек.']


# --- форматирование по-русски ------------------------------------------------------------
def num(x, digits=1):
    s = ('%.*f' % (digits, x)).replace('.', ',')
    whole, _, frac = s.partition(',')
    if len(whole) > 4:
        whole = '{:,}'.format(int(whole)).replace(',', ' ')   # тонкий пробел между тысячами
    return whole + (',' + frac if frac else '')


def watts(w):
    return num(w, 1 if w < 100 else 0) + ' Вт'


def kwh(wh):
    return num(wh / 1000.0, 2 if wh < 10000 else 1) + ' кВт·ч'


def money(v, cur):
    d = 2 if v < 100 else (1 if v < 1000 else 0)
    return num(v, d) + ' ' + cur


def date_ru(iso):
    y, m, d = (int(p) for p in iso.split('-'))
    return '%d %s %d' % (d, MONTHS[m - 1], y) if y != datetime.date.today().year else '%d %s' % (d, MONTHS[m - 1])


# --- хранилище --------------------------------------------------------------------------
def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            d = dict(default)
            d.update(json.load(f))
            return d
    except FileNotFoundError:
        return dict(default)
    except Exception as e:
        log.error('%s не читается (%s) — начинаю с пустого', path, e)
        return dict(default)


def save_json(path, data):
    os.makedirs(APP_SUPPORT, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Energy:
    """Ватт-часы по дням. Ключ — дата ISO, значение — Вт·ч."""

    def __init__(self):
        self.d = load_json(DATA_PATH, {'since': datetime.date.today().isoformat(), 'days': {}})
        self.dirty = False

    def add(self, w, dt):
        day = datetime.date.today().isoformat()
        self.d['days'][day] = self.d['days'].get(day, 0.0) + w * dt / 3600.0
        self.dirty = True

    def today(self):
        return self.d['days'].get(datetime.date.today().isoformat(), 0.0)

    def last_days(self, n):
        first = (datetime.date.today() - datetime.timedelta(days=n - 1)).isoformat()
        return sum(v for k, v in self.d['days'].items() if k >= first)

    def total(self):
        return sum(self.d['days'].values())

    def since(self):
        return self.d.get('since') or datetime.date.today().isoformat()

    def reset(self):
        self.d = {'since': datetime.date.today().isoformat(), 'days': {}}
        self.dirty = True
        self.save()

    def save(self):
        if self.dirty:
            save_json(DATA_PATH, self.d)
            self.dirty = False


def autostart_enabled():
    return os.path.exists(LAUNCH_AGENT)


def set_autostart(on, executable):
    if on:
        os.makedirs(os.path.dirname(LAUNCH_AGENT), exist_ok=True)
        with open(LAUNCH_AGENT, 'w', encoding='utf-8') as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>\n'
                    '  <key>Label</key><string>ru.artem.watt</string>\n'
                    '  <key>ProgramArguments</key><array><string>%s</string></array>\n'
                    '  <key>RunAtLoad</key><true/>\n</dict></plist>\n' % executable)
    elif os.path.exists(LAUNCH_AGENT):
        os.remove(LAUNCH_AGENT)


# --- приложение --------------------------------------------------------------------------
class WattApp:
    def __init__(self):
        self.cfg = load_json(CONFIG_PATH, DEFAULTS)
        self.energy = Energy()
        self.history = deque()          # (время, Вт) за последний час — для средней
        self.last_t = None
        self.last_save = time.monotonic()
        self.power = {}                 # последнее измерение: {'system': Вт, 'cpu': Вт, 'gpu': Вт}
        self.win = None
        self.sc = {}
        self._reset_armed = 0
        self.executable = os.path.abspath(os.path.join(HERE, '..', 'MacOS', APP))
        try:
            self.smc = smc.SMC()
            self.keys = self.smc.find_power_keys()
            log.info('датчики SMC: %s', self.keys)
        except OSError as e:
            self.smc, self.keys = None, {}
            log.error('SMC недоступен: %s', e)
        self.build_ui()
        self.sample()
        self.timer = cocoa.timer(float(self.cfg.get('interval', 2)), self.target, 'tick:')
        if os.environ.get('WATT_DEBUG_MENU'):
            self._debug_t0 = time.monotonic()
        if os.environ.get('WATT_DEBUG_QUIT'):     # выйти через N секунд тем же путём, что «Завершить»
            import threading
            threading.Timer(float(os.environ['WATT_DEBUG_QUIT']), lambda: cocoa.call_on_main(self.target, 'quit:')).start()
        if os.environ.get('WATT_OPEN_SETTINGS'):
            import threading
            threading.Timer(1.5, lambda: cocoa.call_on_main(self.target, 'openConfig:')).start()

    # ------------------------------------------------------------------ меню
    def build_ui(self):
        self.target = cocoa.make_target('WattController', {
            'tick:': self.tick,
            'openConfig:': lambda s: self.open_settings(),
            'quit:': lambda s: self.quit(),
            'fieldChanged:': lambda s: self.fields_changed(),
            'setEfficiency:': lambda s: self.on_slider('psu_efficiency', s),
            'setInterval:': lambda s: self.on_interval(s),
            'setMenubar:': lambda s: self.on_menubar(s),
            'toggleAutostart:': lambda s: self.toggle_autostart(),
            'resetStats:': lambda s: self.reset_stats(),
            'openLog:': lambda s: __import__('subprocess').Popen(['open', '-a', 'Console', LOG_PATH]),
        })
        m = self.menu = cocoa.new_menu()
        t = self.target
        self.small = cocoa.menu_font(12.0)
        self.gray = cocoa.color('disabledControlTextColor')
        self.i_now = cocoa.add(m, cocoa.menu_item('Сейчас: —', enabled=False))
        self.i_parts = cocoa.add(m, cocoa.menu_item('', enabled=False, indent=1))
        self.i_avg = cocoa.add(m, cocoa.menu_item('', enabled=False))
        cocoa.add(m, cocoa.separator())
        self.i_cost = cocoa.add(m, cocoa.menu_item('', enabled=False))
        self.i_today = cocoa.add(m, cocoa.menu_item('', enabled=False))
        self.i_month = cocoa.add(m, cocoa.menu_item('', enabled=False))
        self.i_total = cocoa.add(m, cocoa.menu_item('', enabled=False))
        cocoa.add(m, cocoa.separator())
        cocoa.add(m, cocoa.menu_item('Настройки…', 'openConfig:', t, key=',', mask=cocoa.NSCommandKeyMask))
        cocoa.add(m, cocoa.menu_item('Завершить Watt', 'quit:', t, key='q', mask=cocoa.NSCommandKeyMask))
        self.img = cocoa.image_from_file(os.path.join(HERE, 'menubar.png'))
        self.img_alt = cocoa.image_from_file(os.path.join(HERE, 'menubar-alt.png'))
        self.status_item = cocoa.status_item(self.img, self.img_alt, m)
        self.title_font = cocoa.font(12.0)
        self.title_font_bold = cocoa.font(12.0, bold=True)

    def set_detail(self, item, text):
        cocoa.set_attributed_title(item, cocoa.attributed(text, font=self.small, color=self.gray))
        cocoa.set_hidden(item, not text)

    # ------------------------------------------------------------------ измерение
    def sample(self):
        now = time.monotonic()
        if self.smc is None or not self.keys.get('system'):
            self.power = {}
            self.render()
            return
        try:
            p = self.smc.power(self.keys)
        except OSError as e:
            log.warning('SMC: %s', e)
            p = {}
        k = float(self.cfg.get('psu_efficiency', 100)) / 100.0
        if 'system' in p and k > 0:
            p['wall'] = p['system'] / k              # оценка потребления из розетки
        self.power = p
        w = p.get('wall')
        if w is not None:
            if self.last_t is not None:
                dt = now - self.last_t
                if dt <= 3 * float(self.cfg.get('interval', 2)) + 1:   # большой разрыв = мак спал
                    self.energy.add(w, dt)
            self.last_t = now
            self.history.append((now, w))
            while self.history and now - self.history[0][0] > 3600:
                self.history.popleft()
        if now - self.last_save > 60:
            self.last_save = now
            self.energy.save()
        self.render()

    def tick(self, sender=None):
        self.sample()
        if hasattr(self, '_debug_t0') and time.monotonic() - self._debug_t0 > 3 and not getattr(self, '_debug_open', False):
            self._debug_open = True
            import threading
            threading.Timer(5.0, lambda: cocoa.cancel_menu(self.menu)).start()
            cocoa.popup_status_menu(self.status_item, self.menu)

    def avg_hour(self):
        if not self.history:
            return None
        return sum(w for _, w in self.history) / len(self.history)

    def cost_per_hour(self, w):
        price = float(self.cfg.get('price') or 0)
        return None if price <= 0 or w is None else w / 1000.0 * price

    # ------------------------------------------------------------------ отображение
    def render(self):
        p, cur = self.power, self.cfg.get('currency', '₽')
        w = p.get('wall')
        price = float(self.cfg.get('price') or 0)
        # строка меню
        if w is None:
            title = '— Вт'
        else:
            mode = int(self.cfg.get('menubar', 0))
            parts = []
            if mode in (0, 2):
                parts.append(num(w, 0) + ' Вт')
            if mode in (1, 2) and price > 0:
                parts.append(num(w / 1000.0 * price, 2) + ' ' + cur + '/ч')
            title = ' · '.join(parts) or (num(w, 0) + ' Вт')
        cocoa.set_status_title(self.status_item, cocoa.attributed(title, font=self.title_font, baseline=0.5))
        # меню
        if w is None:
            cocoa.set_title(self.i_now, 'Датчики мощности SMC недоступны' if self.smc is None else 'Нет датчика мощности на этом маке')
            self.set_detail(self.i_parts, 'подробности — в журнале (Настройки → Открыть журнал)')
            for it in (self.i_avg, self.i_cost, self.i_today, self.i_month, self.i_total):
                cocoa.set_hidden(it, True)
            return
        eff = float(self.cfg.get('psu_efficiency', 100))
        cocoa.set_title(self.i_now, 'Сейчас: ' + watts(w) + ('' if eff >= 100 else ' из розетки · %s после БП' % watts(p['system'])))
        det = []
        if 'cpu' in p:
            det.append('процессор ' + watts(p['cpu']))
        if 'gpu' in p:
            det.append('видео ' + watts(p['gpu']))
        self.set_detail(self.i_parts, ' · '.join(det))
        avg = self.avg_hour()
        cocoa.set_hidden(self.i_avg, avg is None)
        if avg is not None:
            span = time.monotonic() - self.history[0][0]
            cocoa.set_title(self.i_avg, 'В среднем за %s: %s' % ('час' if span > 3300 else '%d мин' % max(1, span // 60), watts(avg)))
        if price > 0:
            ch = w / 1000.0 * price
            cocoa.set_title(self.i_cost, 'Стоимость: %s/ч · %s/сутки · ≈ %s/мес' % (money(ch, cur), money(ch * 24, cur), money(ch * 24 * 30, cur)))
            cost = lambda wh: ' · ' + money(wh / 1000.0 * price, cur)   # noqa: E731
        else:
            cocoa.set_title(self.i_cost, 'Цена кВт·ч не задана — Настройки…')
            cost = lambda wh: ''   # noqa: E731
        e = self.energy
        cocoa.set_title(self.i_today, 'Сегодня: ' + kwh(e.today()) + cost(e.today()))
        cocoa.set_title(self.i_month, 'За 30 дней: ' + kwh(e.last_days(30)) + cost(e.last_days(30)))
        cocoa.set_title(self.i_total, 'С %s: %s%s' % (date_ru(e.since()), kwh(e.total()), cost(e.total())))
        for it in (self.i_cost, self.i_today, self.i_month, self.i_total):
            cocoa.set_hidden(it, False)
        if self.win is not None and cocoa.window_visible(self.win):
            self.render_settings_state()

    # ------------------------------------------------------------------ настройки
    def open_settings(self):
        if self.win is None:
            self.build_settings()
        self.sync_settings()
        cocoa.show_window(self.win)

    def build_settings(self):
        t = self.target
        W, H = 500, 420
        self.win = cocoa.make_window('Настройки Watt', W, H, miniaturizable=False)
        v = cocoa.content_view(self.win)
        sc = self.sc = {}
        LW, CX = 160, 180

        def label(text, y):
            return cocoa.add_subview(v, cocoa.make_label(text, 12, y + 3, LW, 17, align=cocoa.NSRightTextAlignment))

        def hint(text, y, x=CX):
            return cocoa.add_subview(v, cocoa.make_label(text, x, y, W - x - 16, 14, small=True, gray=True))

        y = H - 46
        label('Цена электроэнергии:', y)
        sc['price'] = cocoa.add_subview(v, cocoa.make_field('', CX, y, 90, target=t, action='fieldChanged:', placeholder='0,00'))
        sc['currency'] = cocoa.add_subview(v, cocoa.make_field('', CX + 98, y, 44, target=t, action='fieldChanged:'))
        cocoa.add_subview(v, cocoa.make_label('за кВт·ч', CX + 150, y + 3, 120, 17)); y -= 18
        hint('По этой цене считается стоимость в меню.', y); y -= 34
        label('КПД блока питания:', y)
        sc['eff'] = cocoa.add_subview(v, cocoa.make_slider(70, 100, 100, CX, y - 1, 220, 21, t, 'setEfficiency:', ticks=7))
        sc['eff_l'] = cocoa.add_subview(v, cocoa.make_label('', CX + 228, y + 3, 70, 17)); y -= 18
        hint('Датчик меряет мощность после блока питания. Чтобы оценить потребление', y); y -= 14
        hint('из розетки, укажите КПД блока (обычно 85–90 %). 100 % — как есть.', y); y -= 34
        label('В строке меню:', y)
        sc['menubar'] = cocoa.add_subview(v, cocoa.make_popup(['Мощность, Вт', 'Стоимость в час', 'Мощность и стоимость'], CX - 2, y - 2, 224, 26, t, 'setMenubar:')); y -= 36
        label('Обновлять:', y)
        sc['interval'] = cocoa.add_subview(v, cocoa.make_slider(1, 10, 2, CX, y - 1, 220, 21, t, 'setInterval:', ticks=10, ticks_only=True))
        sc['interval_l'] = cocoa.add_subview(v, cocoa.make_label('', CX + 228, y + 3, 90, 17)); y -= 32
        sc['autostart'] = cocoa.add_subview(v, cocoa.make_checkbox('Запускать Watt при входе в систему', CX - 2, y, W - CX - 20, 18, t, 'toggleAutostart:')); y -= 30
        cocoa.add_subview(v, cocoa.make_separator(16, y + 12, W - 32)); y -= 14
        label('Статистика:', y)
        sc['stats_l'] = cocoa.add_subview(v, cocoa.make_label('', CX, y + 3, W - CX - 16, 17)); y -= 22
        sc['sensors_l'] = hint('', y); y -= 16
        sc['reset_b'] = cocoa.add_subview(v, cocoa.make_push('Сбросить статистику', CX - 6, y - 20, 170, 32, t, 'resetStats:'))
        cocoa.add_subview(v, cocoa.make_push('Открыть журнал', CX + 170, y - 20, 140, 32, t, 'openLog:')); y -= 46
        cocoa.add_subview(v, cocoa.make_separator(16, y + 12, W - 32))
        cocoa.add_subview(v, cocoa.make_image_view(cocoa.app_icon(), 24, 14, 56, 56))
        cocoa.add_subview(v, cocoa.make_label('Watt ' + VERSION, 92, 50, 300, 17, bold=True))
        cocoa.add_subview(v, cocoa.make_label('Энергопотребление iMac в строке меню — по датчикам SMC.', 92, 33, W - 100, 15, small=True, gray=True))
        cocoa.add_subview(v, cocoa.make_label('Mac OS X 10.6 · Python 3.12 · IOKit', 92, 18, W - 100, 15, small=True, gray=True))

    def sync_settings(self):
        c, sc = self.cfg, self.sc
        price = float(c.get('price') or 0)
        cocoa.set_field_text(sc['price'], num(price, 2) if price > 0 else '')
        cocoa.set_field_text(sc['currency'], str(c.get('currency', '₽')))
        cocoa.set_slider_value(sc['eff'], c.get('psu_efficiency', 100))
        cocoa.set_label(sc['eff_l'], '%d %%' % int(c.get('psu_efficiency', 100)))
        cocoa.set_popup_index(sc['menubar'], int(c.get('menubar', 0)))
        cocoa.set_slider_value(sc['interval'], c.get('interval', 2))
        cocoa.set_label(sc['interval_l'], 'каждые %d с' % int(c.get('interval', 2)))
        names = {'system': 'система', 'cpu': 'процессор', 'gpu': 'видео'}
        cocoa.set_label(sc['sensors_l'], 'Датчики: ' + (' · '.join('%s %s' % (k, names[r]) for r, k in self.keys.items()) or 'не найдены'))
        self.render_settings_state()

    def render_settings_state(self):
        sc = self.sc
        if not sc:
            return
        cocoa.set_checkbox(sc['autostart'], autostart_enabled())
        e, cur = self.energy, self.cfg.get('currency', '₽')
        price = float(self.cfg.get('price') or 0)
        s = 'с %s · %s' % (date_ru(e.since()), kwh(e.total()))
        if price > 0:
            s += ' · ' + money(e.total() / 1000.0 * price, cur)
        cocoa.set_label(sc['stats_l'], s)
        if self._reset_armed and time.monotonic() - self._reset_armed > 5:
            self._reset_armed = 0
            cocoa.send(sc['reset_b'], 'setTitle:', cocoa.ns('Сбросить статистику'), argtypes=[cocoa.c_void_p])

    def fields_changed(self):
        raw = cocoa.field_text(self.sc['price']).strip().replace(',', '.').replace(' ', '')
        try:
            price = max(0.0, float(raw)) if raw else 0.0
        except ValueError:
            price = float(self.cfg.get('price') or 0)
        cur = cocoa.field_text(self.sc['currency']).strip() or '₽'
        if price != float(self.cfg.get('price') or 0) or cur != self.cfg.get('currency'):
            self.cfg['price'], self.cfg['currency'] = price, cur
            save_json(CONFIG_PATH, self.cfg)
            log.info('цена: %s %s за кВт·ч', price, cur)
        self.sync_settings()
        self.render()

    def on_slider(self, key, sender):
        v = int(round(cocoa.slider_value(sender)))
        if self.cfg.get(key) != v:
            self.cfg[key] = v
            save_json(CONFIG_PATH, self.cfg)
        self.sync_settings()
        self.render()

    def on_interval(self, sender):
        v = int(round(cocoa.slider_value(sender)))
        if self.cfg.get('interval') != v:
            self.cfg['interval'] = v
            save_json(CONFIG_PATH, self.cfg)
            cocoa.send(self.timer, 'invalidate')
            self.timer = cocoa.timer(float(v), self.target, 'tick:')
        self.sync_settings()

    def on_menubar(self, sender):
        self.cfg['menubar'] = cocoa.popup_index(sender)
        save_json(CONFIG_PATH, self.cfg)
        self.render()

    def toggle_autostart(self):
        set_autostart(not autostart_enabled(), self.executable)
        self.render_settings_state()

    def reset_stats(self):
        """Два нажатия за 5 секунд — чтобы не стереть статистику случайно."""
        if not self._reset_armed:
            self._reset_armed = time.monotonic()
            cocoa.send(self.sc['reset_b'], 'setTitle:', cocoa.ns('Точно сбросить?'), argtypes=[cocoa.c_void_p])
            return
        self._reset_armed = 0
        cocoa.send(self.sc['reset_b'], 'setTitle:', cocoa.ns('Сбросить статистику'), argtypes=[cocoa.c_void_p])
        self.energy.reset()
        self.history.clear()
        log.info('статистика сброшена')
        self.render()

    def quit(self):
        self.energy.save()
        cocoa.remove_status_item(self.status_item)
        cocoa.terminate(self.app)


def setup_logging():
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=256 * 1024, backupCount=1, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger().addHandler(h)
    logging.getLogger().setLevel(logging.INFO)


def main():
    setup_logging()
    import signal

    def on_term(signum, frame):
        log.info('сигнал %s — сохраняю и выхожу', signum)
        controller.energy.save()
        cocoa.remove_status_item(controller.status_item)
        os._exit(0)
    signal.signal(signal.SIGTERM, on_term)
    log.info('%s %s запускается, python %s', APP, VERSION, sys.version.split()[0])
    pool = cocoa.alloc_init('NSAutoreleasePool')   # noqa: F841
    app = cocoa.application()
    controller = WattApp()
    controller.app = app
    cocoa.run(app)


if __name__ == '__main__':
    main()
