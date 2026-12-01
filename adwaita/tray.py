# SPDX-License-Identifier: GPL-2.0-or-later
import gi

gi.require_version("Dbusmenu", "0.4")
from gi.repository import Dbusmenu, Gdk, Gio, GLib

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/io/github/zalimannard/QpwgraphAdwaita/StatusNotifierItem"
MENU_PATH = ITEM_PATH + "/Menu"
ITEM_XML = """
<node><interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
</interface></node>
"""


class Tray:
    def __init__(self, window):
        self.window = window
        self.bus = window.get_application().get_dbus_connection()
        self.owner = None
        self.registered = False
        self.has_host = False
        self.token = None
        self.properties = {
            "Category": GLib.Variant("s", "Hardware"),
            "Id": GLib.Variant("s", "qpwgraph-adwaita"),
            "Title": GLib.Variant("s", "qpwgraph (Adwaita)"),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", "org.rncbc.qpwgraph"),
            "Menu": GLib.Variant("o", MENU_PATH),
            "ItemIsMenu": GLib.Variant("b", False),
        }
        self.menu = Dbusmenu.Server.new(MENU_PATH)
        root = Dbusmenu.Menuitem.new()
        self.toggle_item = Dbusmenu.Menuitem.new()
        self.toggle_item.connect("item-activated", lambda *_: self.toggle())
        root.child_append(self.toggle_item)
        quit_item = Dbusmenu.Menuitem.new()
        quit_item.property_set("label", "Выйти")
        quit_item.connect(
            "item-activated", lambda *_: self.window.get_application().quit()
        )
        root.child_append(quit_item)
        self.menu.set_root(root)
        self.visible_handler = window.connect("notify::visible", self.update_label)
        self.update_label()

        interface = Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0]
        self.object_id = self.bus.register_object(
            ITEM_PATH,
            interface,
            self.handle_method,
            lambda _c, _s, _p, _i, prop: self.properties[prop],
            None,
        )
        self.subscription = self.bus.signal_subscribe(
            WATCHER,
            WATCHER,
            None,
            WATCHER_PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            self.host_signal,
        )
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus,
            WATCHER,
            Gio.BusNameWatcherFlags.NONE,
            self.appeared,
            self.vanished,
        )

    @property
    def available(self):
        return self.registered and self.has_host

    def appeared(self, bus, name, owner):
        self.owner = owner
        self.registered = False
        self.has_host = False
        bus.call(
            owner,
            WATCHER_PATH,
            WATCHER,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (ITEM_PATH,)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            self.registration_finished,
            owner,
        )
        self.check_host()

    def registration_finished(self, bus, result, owner):
        try:
            bus.call_finish(result)
        except GLib.Error:
            return
        if self.owner == owner:
            self.registered = True

    def check_host(self):
        self.bus.call(
            self.owner,
            WATCHER_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (WATCHER, "IsStatusNotifierHostRegistered")),
            GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            self.host_checked,
            self.owner,
        )

    def host_checked(self, bus, result, owner):
        try:
            (present,) = bus.call_finish(result).unpack()
        except GLib.Error:
            return
        if self.owner == owner:
            self.has_host = present
            if not present:
                self.reveal_if_hidden()

    def host_signal(self, bus, sender, path, interface, signal, params):
        if sender == self.owner and signal in (
            "StatusNotifierHostRegistered",
            "StatusNotifierHostUnregistered",
        ):
            self.check_host()

    def vanished(self, *_):
        self.owner = None
        self.has_host = self.registered = False
        self.reveal_if_hidden()

    def reveal_if_hidden(self):
        if not self.window.closing and not self.window.get_visible():
            self.window.present()

    def update_label(self, *_):
        self.toggle_item.property_set(
            "label", "Скрыть окно" if self.window.get_visible() else "Показать окно"
        )

    def toggle(self):
        surface = self.window.get_surface()
        minimized = surface and surface.get_state() & Gdk.ToplevelState.MINIMIZED
        if self.window.get_visible() and not minimized:
            self.window.set_visible(False)
        else:
            if self.token:
                self.window.set_startup_id(self.token)
            self.window.present()
        self.token = None

    def handle_method(self, bus, sender, path, interface, method, params, invocation):
        if method == "ProvideXdgActivationToken":
            (self.token,) = params.unpack()
        elif method == "Activate":
            self.toggle()
        invocation.return_value(None)

    def dispose(self):
        self.owner = None
        Gio.bus_unwatch_name(self.watch)
        self.bus.signal_unsubscribe(self.subscription)
        self.bus.unregister_object(self.object_id)
        self.window.disconnect(self.visible_handler)
        self.menu = None
