import sys
import json
import shutil
import struct
import zipfile
import hashlib
import subprocess
import threading
import uuid
from pathlib import Path
import requests
import gdown
import minecraft_launcher_lib
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QPixmap, QImage, QIcon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QFrame, QProgressBar, QMessageBox,
    QLineEdit, QDialog, QFormLayout, QDialogButtonBox, QSpinBox, QCheckBox, QTextBrowser
)

APP_NAME = "GreenCraft Launcher"
DATA_DIR = Path.home() / ".greencraft"
BASE_GAME_DIR = DATA_DIR / "game"
CONFIG_FILE = DATA_DIR / "settings.json"
AUTHLIB_PATH = DATA_DIR / "authlib-injector.jar"

SERVER_MODPACK_ID = "greencraft-server-1.21.1-neoforge"
MODPACK_DRIVE_FILE_ID = "1xjmMsjV0VmQl_I73RTDcfUQd8wh6Vi0_"

DEFAULT_SERVER_NAME = "GreenCraft Server"
DEFAULT_SERVER_IP = ""

DEFAULT_CONFIG = {
    "java_path": "auto",
    "game_dir": str(BASE_GAME_DIR),
    "ram_mb": 4096,
    "only_releases": True,
    "last_selection": SERVER_MODPACK_ID,
    "server_name": DEFAULT_SERVER_NAME,
    "server_ip": DEFAULT_SERVER_IP,
    "after_launch": "minimize",
    "auth_mode": "offline",
    "username": "Player",
    "ely_login": "",
    "ely_access_token": "",
    "ely_client_token": str(uuid.uuid4()),
    "ely_uuid": "",
}


def get_icon_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "icon.ico"


def prefer_javaw(exe_path: str) -> str:
    if not exe_path:
        return exe_path
    p = Path(exe_path)
    if p.name.lower() == "java.exe":
        javaw = p.with_name("javaw.exe")
        if javaw.exists():
            return str(javaw.resolve())
    return exe_path


def load_config():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = DEFAULT_CONFIG.copy()
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    jp = (cfg.get("java_path") or "").strip()
    if not jp or (jp.lower() == "java" and not shutil.which("java") and not shutil.which("javaw")):
        cfg["java_path"] = "auto"
        save_config(cfg)
    return cfg


def save_config(config):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")


def get_instance_dir(base_dir: Path, profile_key: str) -> Path:
    safe_name = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in profile_key)
    inst = base_dir / "instances" / safe_name
    inst.mkdir(parents=True, exist_ok=True)
    return inst


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_empty_files(folder: Path):
    if not folder.exists():
        return
    for p in folder.rglob("*"):
        if p.is_file() and (p.stat().st_size == 0 or p.suffix == ".part"):
            try:
                p.unlink()
            except Exception:
                pass


class NbtServersManager:
    TAG_END = 0
    TAG_BYTE = 1
    TAG_SHORT = 2
    TAG_INT = 3
    TAG_LONG = 4
    TAG_FLOAT = 5
    TAG_DOUBLE = 6
    TAG_BYTE_ARRAY = 7
    TAG_STRING = 8
    TAG_LIST = 9
    TAG_COMPOUND = 10
    TAG_INT_ARRAY = 11
    TAG_LONG_ARRAY = 12

    @classmethod
    def _pack_str(cls, s: str) -> bytes:
        b = s.encode("utf-8")
        return struct.pack(">H", len(b)) + b

    @classmethod
    def _pack_tag_str(cls, name: str, val: str) -> bytes:
        return bytes([cls.TAG_STRING]) + cls._pack_str(name) + cls._pack_str(val)

    @classmethod
    def _pack_tag_byte(cls, name: str, val: int) -> bytes:
        return bytes([cls.TAG_BYTE]) + cls._pack_str(name) + struct.pack(">b", val)

    @classmethod
    def _read_existing_servers(cls, path: Path) -> list:
        if not path.exists():
            return []
        try:
            data = path.read_bytes()
            pos = 0

            def read_u16():
                nonlocal pos
                v = struct.unpack(">H", data[pos:pos + 2])[0]
                pos += 2
                return v

            def read_i32():
                nonlocal pos
                v = struct.unpack(">i", data[pos:pos + 4])[0]
                pos += 4
                return v

            def read_str():
                nonlocal pos
                ln = read_u16()
                s = data[pos:pos + ln].decode("utf-8", errors="replace")
                pos += ln
                return s

            def skip_payload(tag_type):
                nonlocal pos
                if tag_type == cls.TAG_BYTE:
                    pos += 1
                elif tag_type == cls.TAG_SHORT:
                    pos += 2
                elif tag_type in (cls.TAG_INT, cls.TAG_FLOAT):
                    pos += 4
                elif tag_type in (cls.TAG_LONG, cls.TAG_DOUBLE):
                    pos += 8
                elif tag_type == cls.TAG_BYTE_ARRAY:
                    pos += read_i32()
                elif tag_type == cls.TAG_STRING:
                    pos += read_u16()
                elif tag_type == cls.TAG_LIST:
                    sub_t = data[pos]
                    pos += 1
                    cnt = read_i32()
                    for _ in range(cnt):
                        skip_payload(sub_t)
                elif tag_type == cls.TAG_COMPOUND:
                    while pos < len(data):
                        t = data[pos]
                        pos += 1
                        if t == cls.TAG_END:
                            break
                        _ = read_str()
                        skip_payload(t)
                elif tag_type == cls.TAG_INT_ARRAY:
                    pos += read_i32() * 4
                elif tag_type == cls.TAG_LONG_ARRAY:
                    pos += read_i32() * 8

            root_type = data[pos]
            pos += 1
            if root_type != cls.TAG_COMPOUND:
                return []
            _ = read_str()

            servers = []
            while pos < len(data):
                t = data[pos]
                pos += 1
                if t == cls.TAG_END:
                    break
                name = read_str()
                if name == "servers" and t == cls.TAG_LIST:
                    item_type = data[pos]
                    pos += 1
                    count = read_i32()
                    if item_type == cls.TAG_COMPOUND:
                        for _ in range(count):
                            entry = {"name": "Minecraft Server", "ip": "", "acceptTextures": 1}
                            while pos < len(data):
                                st = data[pos]
                                pos += 1
                                if st == cls.TAG_END:
                                    break
                                sname = read_str()
                                if sname in ("name", "ip") and st == cls.TAG_STRING:
                                    entry[sname] = read_str()
                                elif sname == "acceptTextures" and st == cls.TAG_BYTE:
                                    entry["acceptTextures"] = struct.unpack(">b", data[pos:pos + 1])[0]
                                    pos += 1
                                else:
                                    skip_payload(st)
                            if entry["ip"]:
                                servers.append(entry)
                else:
                    skip_payload(t)
            return servers
        except Exception:
            return []

    @classmethod
    def ensure_server_in_dat(cls, instance_dir: Path, server_name: str, server_ip: str):
        ip = (server_ip or "").strip()
        if not ip:
            return
        name = (server_name or "").strip() or "GreenCraft Server"
        dat_path = instance_dir / "servers.dat"

        existing = cls._read_existing_servers(dat_path)
        filtered = [s for s in existing if s.get("ip", "").strip().lower() != ip.lower()]
        all_servers = [{"name": name, "ip": ip, "acceptTextures": 1}] + filtered

        buf = bytearray()
        buf.append(cls.TAG_COMPOUND)
        buf.extend(cls._pack_str(""))
        buf.append(cls.TAG_LIST)
        buf.extend(cls._pack_str("servers"))
        buf.append(cls.TAG_COMPOUND)
        buf.extend(struct.pack(">i", len(all_servers)))

        for srv in all_servers:
            buf.extend(cls._pack_tag_str("name", srv["name"]))
            buf.extend(cls._pack_tag_str("ip", srv["ip"]))
            buf.extend(cls._pack_tag_byte("acceptTextures", int(srv.get("acceptTextures", 1))))
            buf.append(cls.TAG_END)

        buf.append(cls.TAG_END)
        dat_path.write_bytes(bytes(buf))


class WorkerSignals(QObject):
    progress = Signal(str)
    progress_val = Signal(int, int)
    finished = Signal(bool, str, bool)
    versions = Signal(list)
    avatar_loaded = Signal(QPixmap)


class ElyAuth:
    BASE_URL = "https://authserver.ely.by"

    @classmethod
    def authenticate(cls, login: str, password: str, client_token: str):
        payload = {
            "username": login.strip(),
            "password": password,
            "clientToken": client_token,
            "requestUser": True
        }
        resp = requests.post(f"{cls.BASE_URL}/auth/authenticate", json=payload, timeout=15)
        data = resp.json()
        if resp.status_code != 200:
            err = data.get("errorMessage", "Ошибка авторизации Ely.by")
            raise RuntimeError(err)
        profile = data["selectedProfile"]
        return {
            "username": profile["name"],
            "uuid": profile["id"],
            "access_token": data["accessToken"],
            "client_token": data.get("clientToken", client_token)
        }

    @classmethod
    def fetch_avatar(cls, username: str) -> QPixmap:
        url = f"http://skinsystem.ely.by/skins/{username}.png"
        try:
            resp = requests.get(url, timeout=8)
            if resp.status_code == 200:
                img = QImage.fromData(resp.content)
                if not img.isNull():
                    face = img.copy(8, 8, 8, 8).scaled(42, 42, Qt.KeepAspectRatio, Qt.FastTransformation)
                    return QPixmap.fromImage(face)
        except Exception:
            pass
        return QPixmap()


class LauncherWorker:
    def __init__(self, signals: WorkerSignals):
        self.signals = signals

    def ensure_authlib_injector(self):
        if AUTHLIB_PATH.exists() and AUTHLIB_PATH.stat().st_size > 100_000:
            return AUTHLIB_PATH
        self.signals.progress.emit("Скачивание authlib-injector для скинов Ely.by...")
        meta = requests.get("https://authlib-injector.yushi.moe/artifact/latest.json", timeout=15).json()
        jar_url = meta["download_url"]
        with requests.get(jar_url, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(AUTHLIB_PATH, "wb") as f:
                for chunk in r.iter_content(8192):
                    f.write(chunk)
        return AUTHLIB_PATH

    def resolve_java_executable(
        self, base_dir: Path, version_id: str, configured_java: str, callback: dict, force_java21: bool = False
    ) -> str:
        cfg_val = (configured_java or "").strip()
        if cfg_val and cfg_val.lower() not in ("auto", "авто", "java"):
            if Path(cfg_val).exists():
                return prefer_javaw(cfg_val)
            raise RuntimeError(f"Указанный файл Java не найден: {cfg_val}")

        if cfg_val.lower() == "java":
            javaw_sys = shutil.which("javaw")
            if javaw_sys:
                return javaw_sys
            if shutil.which("java"):
                return "java"

        runtime_name = "java-runtime-delta" if force_java21 else None
        if not runtime_name:
            ver_json = base_dir / "versions" / version_id / f"{version_id}.json"
            if ver_json.exists():
                try:
                    data = json.loads(ver_json.read_text(encoding="utf-8"))
                    runtime_name = data.get("javaVersion", {}).get("component")
                except Exception:
                    pass

        if not runtime_name:
            runtime_name = "java-runtime-delta"

        try:
            exe_path = minecraft_launcher_lib.runtime.get_executable_path(runtime_name, str(base_dir))
            if exe_path and Path(exe_path).exists():
                return prefer_javaw(str(Path(exe_path).resolve()))
        except Exception:
            pass

        label = "Java 21" if runtime_name == "java-runtime-delta" else f"Java ({runtime_name})"
        self.signals.progress.emit(f"Автоматическая загрузка {label} (от Mojang)...")
        clean_empty_files(base_dir / "runtime")
        minecraft_launcher_lib.runtime.install_jvm_runtime(runtime_name, str(base_dir), callback=callback)

        exe_path = minecraft_launcher_lib.runtime.get_executable_path(runtime_name, str(base_dir))
        if exe_path and Path(exe_path).exists():
            return prefer_javaw(str(Path(exe_path).resolve()))

        raise RuntimeError(
            f"Не удалось автоматически установить {label}. Укажите путь к javaw.exe вручную в настройках."
        )

    def fetch_versions(self):
        try:
            ver_list = minecraft_launcher_lib.utils.get_version_list()
            self.signals.versions.emit(ver_list)
            self.signals.progress.emit(f"Сборка сервера и {len(ver_list)} версий Minecraft готовы к запуску")
        except Exception as e:
            self.signals.versions.emit([])
            self.signals.progress.emit(f"Офлайн-режим списка версий ({e})")

    def sync_modpack_zip(self, instance_dir: Path, force_redownload: bool = False):
        marker_file = instance_dir / ".modpack_state.json"
        if not force_redownload and marker_file.exists() and (instance_dir / "mods").exists():
            try:
                state = json.loads(marker_file.read_text(encoding="utf-8"))
                if state.get("file_id") == MODPACK_DRIVE_FILE_ID and any((instance_dir / "mods").iterdir()):
                    self.signals.progress.emit("Файлы сборки уже установлены (пропуск загрузки).")
                    return
            except Exception:
                pass

        cache_dir = DATA_DIR / "drive_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        zip_target = cache_dir / "modpack.zip"
        part_target = cache_dir / "modpack.zip.part"

        if part_target.exists():
            part_target.unlink(missing_ok=True)

        self.signals.progress.emit("Скачивание архива сборки modpack.zip с Google Диска...")
        url = f"https://drive.google.com/uc?id={MODPACK_DRIVE_FILE_ID}"
        result = gdown.download(url, str(part_target), quiet=True, fuzzy=True)
        if not result or not part_target.exists() or part_target.stat().st_size == 0:
            part_target.unlink(missing_ok=True)
            raise RuntimeError(
                "Не удалось скачать modpack.zip с Google Диска. Проверьте интернет и доступ по ссылке."
            )

        if not zipfile.is_zipfile(part_target):
            part_target.unlink(missing_ok=True)
            raise RuntimeError(
                "Скачанный файл не является ZIP-архивом (возможно, Google Диск временно ограничил скачивание)."
            )

        part_target.replace(zip_target)
        zip_hash = file_sha256(zip_target)

        old_mods = instance_dir / "mods"
        if old_mods.exists():
            shutil.rmtree(old_mods, ignore_errors=True)

        extract_tmp = cache_dir / "extracted_modpack"
        if extract_tmp.exists():
            shutil.rmtree(extract_tmp, ignore_errors=True)
        extract_tmp.mkdir(parents=True, exist_ok=True)

        self.signals.progress.emit("Распаковка modpack.zip в папку сборки...")
        with zipfile.ZipFile(zip_target, "r") as zf:
            members = zf.infolist()
            total = max(1, len(members))
            for idx, member in enumerate(members, 1):
                zf.extract(member, extract_tmp)
                if idx % 10 == 0 or idx == total:
                    self.signals.progress_val.emit(idx, total)

        top_items = list(extract_tmp.iterdir())
        source_root = extract_tmp
        known_dirs = {
            "mods", "config", "resourcepacks", "shaderpacks", "versions",
            "libraries", "assets", "scripts", "kubejs", "defaultconfigs"
        }
        if len(top_items) == 1 and top_items[0].is_dir() and top_items[0].name.lower() not in known_dirs:
            source_root = top_items[0]

        for item in source_root.iterdir():
            if item.name in ("launcher_profiles.json", "tlauncher_profiles.json"):
                continue
            if item.name.lower() == "home" and item.is_dir():
                for sub in item.iterdir():
                    self._copy_entry(sub, instance_dir / sub.name)
                continue
            if item.suffix.lower() == ".jar" and item.is_file():
                mods_dir = instance_dir / "mods"
                mods_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, mods_dir / item.name)
            else:
                self._copy_entry(item, instance_dir / item.name)

        shutil.rmtree(extract_tmp, ignore_errors=True)
        marker_file.write_text(
            json.dumps({"file_id": MODPACK_DRIVE_FILE_ID, "sha256": zip_hash}, indent=2),
            encoding="utf-8"
        )

    def _copy_entry(self, src: Path, dst: Path):
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            for child in src.iterdir():
                self._copy_entry(child, dst / child.name)
        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    def _make_callback(self):
        max_progress = [100]

        def set_max(m):
            max_progress[0] = m if m > 0 else 100
            self.signals.progress_val.emit(0, max_progress[0])

        def set_prog(v):
            self.signals.progress_val.emit(v, max_progress[0])

        return {
            "setStatus": lambda text: self.signals.progress.emit(text),
            "setProgress": set_prog,
            "setMax": set_max,
        }

    def update_modpack_only(self, config):
        base_dir = Path(config["game_dir"]).expanduser()
        instance_dir = get_instance_dir(base_dir, SERVER_MODPACK_ID)
        self.sync_modpack_zip(instance_dir, force_redownload=True)
        NbtServersManager.ensure_server_in_dat(
            instance_dir, config.get("server_name", DEFAULT_SERVER_NAME), config.get("server_ip", DEFAULT_SERVER_IP)
        )
        self.signals.finished.emit(True, "Архив сборки modpack.zip успешно обновлён и распакован!", False)

    def install_and_launch(self, config, selection_data: dict):
        base_dir = Path(config["game_dir"]).expanduser()
        base_dir.mkdir(parents=True, exist_ok=True)
        clean_empty_files(base_dir / "libraries")
        callback = self._make_callback()

        mode = selection_data["type"]
        if mode == "server_modpack":
            mc_version = "1.21.1"
            instance_dir = get_instance_dir(base_dir, SERVER_MODPACK_ID)

            java_exec = self.resolve_java_executable(
                base_dir, mc_version, config.get("java_path", "auto"), callback, force_java21=True
            )

            self.signals.progress.emit("Проверка базовой версии Minecraft 1.21.1...")
            minecraft_launcher_lib.install.install_minecraft_version(mc_version, str(base_dir), callback=callback)

            installed = minecraft_launcher_lib.utils.get_installed_versions(str(base_dir))
            neoforge_vers = [v["id"] for v in installed if "neoforge" in v["id"].lower() and "21.1" in v["id"]]
            if not neoforge_vers:
                self.signals.progress.emit("Установка загрузчика модов NeoForge для 1.21.1...")
                loader = minecraft_launcher_lib.mod_loader.get_mod_loader("neoforge")
                loader.install(mc_version, str(base_dir), callback=callback, java=java_exec)
                installed = minecraft_launcher_lib.utils.get_installed_versions(str(base_dir))
                neoforge_vers = [v["id"] for v in installed if "neoforge" in v["id"].lower() and "21.1" in v["id"]]

            if not neoforge_vers:
                raise RuntimeError("Не удалось установить NeoForge 1.21.1.")

            launch_version_id = neoforge_vers[-1]
            self.sync_modpack_zip(instance_dir, force_redownload=False)

            NbtServersManager.ensure_server_in_dat(
                instance_dir,
                config.get("server_name", DEFAULT_SERVER_NAME),
                config.get("server_ip", DEFAULT_SERVER_IP),
            )
            display_title = "Сборка сервера (1.21.1 NeoForge)"
        else:
            mc_version = selection_data["version_id"]
            instance_dir = get_instance_dir(base_dir, f"vanilla-{mc_version}")

            self.signals.progress.emit(f"Загрузка и проверка Minecraft {mc_version}...")
            minecraft_launcher_lib.install.install_minecraft_version(mc_version, str(base_dir), callback=callback)
            java_exec = self.resolve_java_executable(
                base_dir, mc_version, config.get("java_path", "auto"), callback, force_java21=False
            )
            launch_version_id = mc_version
            display_title = f"Minecraft {mc_version}"

        ram = int(config.get("ram_mb", 4096))
        jvm_args = [f"-Xmx{ram}M", f"-Xms{max(512, ram // 2)}M"]

        if config.get("auth_mode") == "ely" and config.get("ely_access_token"):
            authlib_jar = self.ensure_authlib_injector()
            jvm_args.append(f"-javaagent:{authlib_jar}=ely.by")
            options = {
                "username": config["username"],
                "uuid": config["ely_uuid"],
                "token": config["ely_access_token"],
                "jvmArguments": jvm_args,
                "executablePath": java_exec,
                "gameDirectory": str(instance_dir),
            }
        else:
            offline_uuid = str(uuid.uuid3(uuid.NAMESPACE_DNS, f"OfflinePlayer:{config['username']}"))
            options = {
                "username": config.get("username") or "Player",
                "uuid": offline_uuid,
                "token": "0",
                "jvmArguments": jvm_args,
                "executablePath": java_exec,
                "gameDirectory": str(instance_dir),
            }

        self.signals.progress.emit(f"Запуск {display_title}...")
        cmd = minecraft_launcher_lib.command.get_minecraft_command(launch_version_id, str(base_dir), options)
        creation_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        subprocess.Popen(cmd, cwd=str(instance_dir), creationflags=creation_flags)
        self.signals.finished.emit(True, f"{display_title} запущен!", True)


class AccountDialog(QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Управление аккаунтом (Ely.by / Офлайн)")
        self.setMinimumWidth(420)
        self.config = config.copy()

        layout = QFormLayout(self)
        self.use_ely = QCheckBox("Использовать аккаунт Ely.by (скины и плащи)")
        self.use_ely.setChecked(config.get("auth_mode") == "ely")
        self.use_ely.toggled.connect(self.toggle_fields)
        layout.addRow(self.use_ely)

        self.offline_nick = QLineEdit(config.get("username", "Player"))
        self.ely_login = QLineEdit(config.get("ely_login", ""))
        self.ely_login.setPlaceholderText("Никнейм или E-mail на Ely.by")
        self.ely_pass = QLineEdit()
        self.ely_pass.setEchoMode(QLineEdit.Password)
        self.ely_pass.setPlaceholderText("Пароль (или пароль:код_2FA)")

        layout.addRow("Никнейм (Офлайн):", self.offline_nick)
        layout.addRow("Логин Ely.by:", self.ely_login)
        layout.addRow("Пароль Ely.by:", self.ely_pass)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.process_auth)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.toggle_fields(self.use_ely.isChecked())

    def toggle_fields(self, is_ely):
        self.offline_nick.setEnabled(not is_ely)
        self.ely_login.setEnabled(is_ely)
        self.ely_pass.setEnabled(is_ely)

    def process_auth(self):
        if not self.use_ely.isChecked():
            nick = self.offline_nick.text().strip() or "Player"
            self.config["auth_mode"] = "offline"
            self.config["username"] = nick
            self.accept()
            return

        login = self.ely_login.text().strip()
        password = self.ely_pass.text()
        if not login or not password:
            QMessageBox.warning(self, "Ошибка", "Введите логин и пароль от аккаунта Ely.by.")
            return
        try:
            res = ElyAuth.authenticate(login, password, self.config["ely_client_token"])
            self.config.update({
                "auth_mode": "ely",
                "ely_login": login,
                "username": res["username"],
                "ely_uuid": res["uuid"],
                "ely_access_token": res["access_token"],
                "ely_client_token": res["client_token"],
            })
            QMessageBox.information(self, "Успешно", f"Вы вошли как {res['username']} (Ely.by)!")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Ошибка входа Ely.by", str(e))


class SettingsDialog(QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройки лаунчера")
        self.setMinimumWidth(540)
        self.config = config.copy()

        layout = QFormLayout(self)
        self.server_name = QLineEdit(config.get("server_name", DEFAULT_SERVER_NAME))
        self.server_name.setPlaceholderText("GreenCraft Server")
        self.server_ip = QLineEdit(config.get("server_ip", DEFAULT_SERVER_IP))
        self.server_ip.setPlaceholderText("Например: play.greencraft.ru или 123.45.67.89:25565")

        self.java = QLineEdit(config.get("java_path", "auto"))
        self.java.setPlaceholderText("auto (рекомендуется) или полный путь к javaw.exe")
        self.game = QLineEdit(config.get("game_dir", str(BASE_GAME_DIR)))
        self.ram = QSpinBox()
        self.ram.setRange(1024, 32768)
        self.ram.setSingleStep(512)
        self.ram.setSuffix(" МБ")
        self.ram.setValue(int(config.get("ram_mb", 4096)))

        self.after_launch = QComboBox()
        self.after_launch.addItem("Свернуть лаунчер в панель задач", "minimize")
        self.after_launch.addItem("Закрыть лаунчер после запуска игры", "close")
        self.after_launch.addItem("Оставить лаунчер открытым", "keep")
        idx = self.after_launch.findData(config.get("after_launch", "minimize"))
        if idx >= 0:
            self.after_launch.setCurrentIndex(idx)

        self.only_releases = QCheckBox("Показывать только стабильные релизы в списке обычных версий")
        self.only_releases.setChecked(config.get("only_releases", True))

        note = QLabel(
            "Указанный IP автоматически добавляется в меню «Сетевая игра» при запуске серверной сборки. "
            "Режим Java «auto» сам скачивает Java 21 и запускает игру без консольного окна."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#8fa393; font-size:11px;")

        layout.addRow("Название сервера:", self.server_name)
        layout.addRow("IP-адрес сервера:", self.server_ip)
        layout.addRow("Путь к Java (auto / javaw.exe):", self.java)
        layout.addRow("Корневая папка игры:", self.game)
        layout.addRow("Выделение памяти (ОЗУ):", self.ram)
        layout.addRow("После запуска игры:", self.after_launch)
        layout.addRow(self.only_releases)
        layout.addRow(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def accept(self):
        self.config.update({
            "server_name": self.server_name.text().strip() or DEFAULT_SERVER_NAME,
            "server_ip": self.server_ip.text().strip(),
            "java_path": self.java.text().strip() or "auto",
            "game_dir": self.game.text().strip() or str(BASE_GAME_DIR),
            "ram_mb": self.ram.value(),
            "after_launch": self.after_launch.currentData(),
            "only_releases": self.only_releases.isChecked(),
        })
        super().accept()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config = load_config()
        self.all_versions = []
        self.signals = WorkerSignals()
        self.signals.progress.connect(self.set_status)
        self.signals.progress_val.connect(self.update_progress)
        self.signals.finished.connect(self.on_finished)
        self.signals.versions.connect(self.on_versions_loaded)
        self.signals.avatar_loaded.connect(self.set_avatar)

        self.setWindowTitle(APP_NAME)
        icon_file = get_icon_path()
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        self.setFixedSize(940, 570)
        self.build_ui()
        self.apply_tlegacy_theme()
        self.update_account_ui()
        self.populate_versions()
        self.refresh_versions()

    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(52)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(20, 0, 20, 0)

        logo = QLabel("GREENCRAFT // LEGACY")
        logo.setObjectName("logo")
        h_layout.addWidget(logo)
        h_layout.addStretch()

        self.update_pack_btn = QPushButton("↓ Перекачать modpack.zip")
        self.update_pack_btn.setToolTip("Принудительно скачать свежий архив модов с Google Диска")
        self.update_pack_btn.clicked.connect(self.force_update_modpack)
        h_layout.addWidget(self.update_pack_btn)

        self.refresh_btn = QPushButton("↻ Список версий")
        self.refresh_btn.clicked.connect(self.refresh_versions)
        h_layout.addWidget(self.refresh_btn)

        folder_btn = QPushButton("📁 Папка версии")
        folder_btn.clicked.connect(self.open_selected_instance_folder)
        h_layout.addWidget(folder_btn)
        main_layout.addWidget(header)

        body = QFrame()
        body.setObjectName("body")
        b_layout = QVBoxLayout(body)
        b_layout.setContentsMargins(24, 20, 24, 20)

        self.info_box = QTextBrowser()
        self.info_box.setObjectName("infoBox")
        b_layout.addWidget(self.info_box)
        main_layout.addWidget(body, 1)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        main_layout.addWidget(self.progress)

        bottom_bar = QFrame()
        bottom_bar.setObjectName("bottomBar")
        bottom_bar.setFixedHeight(84)
        bot_layout = QHBoxLayout(bottom_bar)
        bot_layout.setContentsMargins(18, 12, 18, 12)
        bot_layout.setSpacing(12)

        acc_frame = QFrame()
        acc_frame.setObjectName("controlBox")
        acc_layout = QHBoxLayout(acc_frame)
        acc_layout.setContentsMargins(8, 4, 8, 4)

        self.avatar_lbl = QLabel()
        self.avatar_lbl.setFixedSize(42, 42)
        self.avatar_lbl.setStyleSheet("background:#1c261e; border-radius:4px;")
        acc_layout.addWidget(self.avatar_lbl)

        self.account_btn = QPushButton("Player\n[Офлайн]")
        self.account_btn.setObjectName("flatBtn")
        self.account_btn.clicked.connect(self.open_account_dialog)
        acc_layout.addWidget(self.account_btn)
        bot_layout.addWidget(acc_frame)

        self.version_combo = QComboBox()
        self.version_combo.setMinimumWidth(310)
        self.version_combo.setFixedHeight(48)
        self.version_combo.currentIndexChanged.connect(self.on_version_selected)
        bot_layout.addWidget(self.version_combo)

        settings_btn = QPushButton("⚙")
        settings_btn.setFixedSize(48, 48)
        settings_btn.setToolTip("Настройки лаунчера")
        settings_btn.clicked.connect(self.open_settings)
        bot_layout.addWidget(settings_btn)

        bot_layout.addStretch()

        self.play_btn = QPushButton("ВОЙТИ В ИГРУ")
        self.play_btn.setObjectName("playBtn")
        self.play_btn.setFixedSize(210, 52)
        self.play_btn.clicked.connect(self.start_game)
        bot_layout.addWidget(self.play_btn)

        main_layout.addWidget(bottom_bar)

        self.status_lbl = QLabel("  Готов к работе")
        self.status_lbl.setObjectName("statusBar")
        self.status_lbl.setFixedHeight(24)
        main_layout.addWidget(self.status_lbl)

    def apply_tlegacy_theme(self):
        self.setStyleSheet("""
        QWidget { background:#121613; color:#e6efe8; font-family:'Segoe UI', sans-serif; font-size:13px; }
        #header { background:#0d100e; border-bottom:1px solid #222c24; }
        #logo { color:#5ce075; font-size:15px; font-weight:800; letter-spacing:1.5px; }
        #body { background:#141915; }
        #infoBox { background:#181f1a; border:1px solid #263329; border-radius:8px; padding:16px; }
        #bottomBar { background:#0e120f; border-top:1px solid #243026; }
        #controlBox { background:#171e18; border:1px solid #28362b; border-radius:6px; }
        #statusBar { background:#090c0a; color:#8fa393; font-size:11px; border-top:1px solid #19211b; }
        QPushButton { background:#1b241d; border:1px solid #2d3d30; border-radius:6px; padding:6px 12px; font-weight:600; }
        QPushButton:hover { background:#233026; border-color:#5ce075; }
        QPushButton:disabled { background:#161d17; color:#5a695d; border-color:#222c24; }
        QPushButton#flatBtn { background:transparent; border:none; text-align:left; font-size:13px; }
        QPushButton#playBtn { background:#48c760; color:#071209; border:none; border-radius:6px; font-size:15px; font-weight:800; }
        QPushButton#playBtn:hover { background:#5ee077; }
        QPushButton#playBtn:disabled { background:#28382b; color:#6b7d6f; }
        QComboBox { background:#171e18; border:1px solid #2d3d30; border-radius:6px; padding:0 12px; font-weight:700; }
        QComboBox::drop-down { border:none; width:28px; }
        QProgressBar { background:#141a15; border:none; }
        QProgressBar::chunk { background:#5ce075; }
        QLineEdit, QSpinBox { background:#111712; border:1px solid #2e3e32; border-radius:5px; padding:6px; color:#fff; }
        """)

    def set_status(self, text):
        self.status_lbl.setText(f"  {text}")

    def update_progress(self, val, max_val):
        self.progress.setRange(0, max_val)
        self.progress.setValue(val)

    def set_avatar(self, pixmap: QPixmap):
        if not pixmap.isNull():
            self.avatar_lbl.setPixmap(pixmap)

    def update_account_ui(self):
        mode = "Ely.by" if self.config.get("auth_mode") == "ely" else "Офлайн"
        user = self.config.get("username", "Player")
        self.account_btn.setText(f"{user}\n[{mode}]")
        if mode == "Ely.by":
            threading.Thread(
                target=lambda: self.signals.avatar_loaded.emit(ElyAuth.fetch_avatar(user)),
                daemon=True
            ).start()
        else:
            self.avatar_lbl.clear()

    def open_account_dialog(self):
        dlg = AccountDialog(self.config, self)
        if dlg.exec():
            self.config = dlg.config
            save_config(self.config)
            self.update_account_ui()

    def open_settings(self):
        dlg = SettingsDialog(self.config, self)
        if dlg.exec():
            self.config = dlg.config
            save_config(self.config)
            self.set_status("Настройки сохранены")
            self.populate_versions()

    def open_selected_instance_folder(self):
        data = self.version_combo.currentData()
        base_dir = Path(self.config["game_dir"]).expanduser()
        if isinstance(data, dict) and data.get("type") == "server_modpack":
            target = get_instance_dir(base_dir, SERVER_MODPACK_ID)
        elif isinstance(data, dict) and data.get("version_id"):
            target = get_instance_dir(base_dir, f"vanilla-{data['version_id']}")
        else:
            target = base_dir
        target.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(f'explorer "{target}"')

    def refresh_versions(self):
        self.set_status("Получение списка версий Minecraft...")
        worker = LauncherWorker(self.signals)
        threading.Thread(target=worker.fetch_versions, daemon=True).start()

    def on_versions_loaded(self, ver_list):
        self.all_versions = ver_list
        self.populate_versions()

    def populate_versions(self):
        self.version_combo.blockSignals(True)
        self.version_combo.clear()

        base_dir = Path(self.config["game_dir"]).expanduser()
        installed_ids = {
            v["id"] for v in minecraft_launcher_lib.utils.get_installed_versions(str(base_dir))
        }

        server_payload = {
            "type": "server_modpack",
            "key": SERVER_MODPACK_ID,
            "version_id": "1.21.1",
        }
        self.version_combo.addItem("★ Сборка сервера • 1.21.1 NeoForge", server_payload)

        only_rel = self.config.get("only_releases", True)
        filtered = [v for v in self.all_versions if not only_rel or v.get("type") == "release"]

        last_sel = self.config.get("last_selection", SERVER_MODPACK_ID)
        select_idx = 0

        for idx, v in enumerate(filtered, start=1):
            vid = v["id"]
            vtype = "Релиз" if v.get("type") == "release" else v.get("type", "")
            mark = " ✓" if vid in installed_ids else ""
            payload = {
                "type": "vanilla",
                "key": f"vanilla-{vid}",
                "version_id": vid,
            }
            self.version_combo.addItem(f"Minecraft {vid} ({vtype}){mark}", payload)
            if payload["key"] == last_sel:
                select_idx = idx

        self.version_combo.setCurrentIndex(select_idx)
        self.version_combo.blockSignals(False)
        self.on_version_selected(select_idx)

    def on_version_selected(self, index):
        data = self.version_combo.itemData(index)
        if not isinstance(data, dict):
            return
        self.config["last_selection"] = data["key"]
        save_config(self.config)

        base_dir = Path(self.config["game_dir"]).expanduser()
        if data["type"] == "server_modpack":
            inst_path = base_dir / "instances" / SERVER_MODPACK_ID
            srv_ip = (self.config.get("server_ip") or "").strip()
            srv_info = (
                f"<code>{srv_ip}</code> (добавляется в меню «Сетевая игра» автоматически)"
                if srv_ip else
                "не указан (можно вписать IP в настройках ⚙)"
            )
            self.info_box.setHtml(f"""
                <h2 style="color:#6ee787; margin-top:0;">★ Серверная сборка GreenCraft • 1.21.1 NeoForge</h2>
                <p style="color:#d4e3d7;">Официальная сборка для игры на сервере. При нажатии <b>«ВОЙТИ В ИГРУ»</b> лаунчер автоматически установит <b>Java 21</b>, клиент <b>Minecraft 1.21.1 + NeoForge</b> и распакует <code>modpack.zip</code> с Google Диска.</p>
                <ul style="color:#9eb0a2; line-height:1.6;">
                    <li><b>Адрес сервера:</b> {srv_info}</li>
                    <li><b>Изолированная папка сборки:</b> <code>{inst_path}</code></li>
                    <li><b>Скины:</b> полная поддержка системы <b>Ely.by</b>.</li>
                </ul>
            """)
        else:
            vid = data["version_id"]
            inst_path = base_dir / "instances" / f"vanilla-{vid}"
            self.info_box.setHtml(f"""
                <h2 style="color:#6ee787; margin-top:0;">Minecraft {vid} (Отдельный профиль)</h2>
                <p style="color:#d4e3d7;">Чистая версия Minecraft Java Edition. Лаунчер автоматически подберёт и загрузит подходящую версию Java, а все миры и настройки сохранятся отдельно от серверной сборки.</p>
                <ul style="color:#9eb0a2; line-height:1.6;">
                    <li><b>Изолированная папка версии:</b> <code>{inst_path}</code></li>
                    <li><b>Скины:</b> поддержка <b>Ely.by</b> (через authlib-injector) или офлайн-режим.</li>
                </ul>
            """)

    def _set_busy(self, busy: bool):
        self.play_btn.setEnabled(not busy)
        self.update_pack_btn.setEnabled(not busy)
        if busy:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)

    def force_update_modpack(self):
        self._set_busy(True)
        worker = LauncherWorker(self.signals)
        threading.Thread(
            target=self._run_update_safe, args=(worker, self.config.copy()), daemon=True
        ).start()

    def _run_update_safe(self, worker, cfg):
        try:
            worker.update_modpack_only(cfg)
        except Exception as e:
            self.signals.finished.emit(False, str(e), False)

    def start_game(self):
        data = self.version_combo.currentData()
        if not isinstance(data, dict):
            QMessageBox.warning(self, "Версия не выбрана", "Выберите сборку или версию Minecraft.")
            return
        self._set_busy(True)
        worker = LauncherWorker(self.signals)
        threading.Thread(
            target=self._run_safe, args=(worker, self.config.copy(), data), daemon=True
        ).start()

    def _run_safe(self, worker, cfg, selection_data):
        try:
            worker.install_and_launch(cfg, selection_data)
        except Exception as e:
            self.signals.finished.emit(False, str(e), False)

    def on_finished(self, ok, message, is_game_launch=False):
        self._set_busy(False)
        self.progress.setValue(100 if ok else 0)
        self.set_status(message)
        if ok:
            self.populate_versions()
            if is_game_launch:
                action = self.config.get("after_launch", "minimize")
                if action == "close":
                    QApplication.quit()
                elif action == "minimize":
                    self.showMinimized()
        else:
            QMessageBox.critical(self, "Ошибка", message)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
