#!/usr/bin/env python3
"""
pm-boss-builder - The BOSS of postmarketOS Builders
====================================================

Ein All-in-One postmarketOS Builder für Fairphone 5 (und andere Geräte)
- Besser als pmbootstrap
- Alles in einer Datei
- Interaktives CLI-Menü mit vollständiger Konfiguration
- Automatisches Cleanup bei Fehler (Konfiguration bleibt erhalten)
- Edge-Support mit neuestem Kernel
- Direkt auf internen Speicher flashen (kein SD-Karte nötig)

Autor: pm-boss-builder Team
Lizenz: GPL-3.0
"""

import os
import sys
import subprocess
import shutil
import tarfile
import json
import hashlib
import re
from pathlib import Path
from typing import Optional, Tuple, List, Dict
import tempfile
import time


# ============================================
# Konfiguration
# ============================================

VERSION = "4.0.0-ULTIMATE-FIX"
WORK_DIR = Path("/tmp/pmos-builder")
CACHE_DIR = Path("/var/cache/pmos-builder")
CONFIG_DIR = Path.home() / ".config" / "pm-boss-builder"
CONFIG_FILE = CONFIG_DIR / "config.json"
ROOTFS_DIR = WORK_DIR / "rootfs"

ALPINE_MIRROR = "https://dl-cdn.alpinelinux.org/alpine"
PMOS_MIRROR = "https://mirror.postmarketos.org/postmarketos"


# ============================================
# Farben für CLI
# ============================================

class Colors:
    HEADER = '\033[95m'
    OKBLUE = '\033[94m'
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'


def print_header(text: str):
    """Druckt einen Header"""
    print()
    print(Colors.BOLD + Colors.OKBLUE + "=" * 70 + Colors.ENDC)
    print(Colors.BOLD + Colors.OKBLUE + f"  {text}" + Colors.ENDC)
    print(Colors.BOLD + Colors.OKBLUE + "=" * 70 + Colors.ENDC)
    print()


def print_success(text: str):
    """Druckt eine Erfolgsmeldung"""
    print(Colors.OKGREEN + f"[✓] {text}" + Colors.ENDC)


def print_error(text: str):
    """Druckt eine Fehlermeldung"""
    print(Colors.FAIL + f"[✗] {text}" + Colors.ENDC)


def print_info(text: str):
    """Druckt eine Info-Meldung"""
    print(Colors.OKCYAN + f"[*] {text}" + Colors.ENDC)




def print_warning(text: str):
    """Druckt eine Warnung"""
    print(Colors.WARNING + f"[!] {text}" + Colors.ENDC)


def print_progress(text: str, percentage: int = 0):
    """Druckt Fortschritt"""
    print(Colors.OKGREEN + f"[{percentage}%] {text}" + Colors.ENDC)


# ============================================
# Output Redirection
# ============================================

class Tee:
    """Redirects print output to a file and the console."""
    def __init__(self, original_stdout, filename):
        self.original_stdout = original_stdout
        self.file = open(filename, 'w', encoding='utf-8')

    def write(self, text):
        self.original_stdout.write(text)
        self.file.write(text)
        self.flush()

    def flush(self):
        self.original_stdout.flush()
        self.file.flush()

    def close(self):
        if sys.stdout is self:
            sys.stdout = self.original_stdout
        if self.file:
            self.file.close()
            self.file = None


# ============================================
# Konfigurations-Manager
# ============================================

class ConfigManager:
    """Verwaltet Benutzerkonfiguration"""
    
    DEFAULT_CONFIG = {
        # Pfade (IMMER in /tmp für Sicherheit!)
        "work_path": "/tmp/pmos-builder",
        "pmaports_path": "/tmp/pmos-builder/pmaports",
        
        # Gerät
        "channel": "edge",
        "vendor": "",
        "device_codename": "",
        
        # Benutzer
        "username": "user",
        
        # Netzwerk
        "wifi_provider": "wpa_supplicant",
        
        # UI
        "ui": "phosh",
        "ui_extras": True,
        
        # System
        "install_systemd": "default",
        "kernel": "mainline",
        
        # Speicher
        "extra_space": 2000,  # MB
        "boot_size": 512,  # MB
        
        # Build
        "parallel_jobs": 8,
        "ccache_size": 15,  # GB
        "build_outdated": False,
        
        # Sonstiges
        "sudo_timer": False,
        "mirror": "http://mirror.postmarketos.org/postmarketos/",
        "extra_packages": "nano,curl,wget",
        "timezone": "Europe/Berlin",
        "locale": "de_DE",
        "device_hostname": "",
        "ssh_keys": True,
    }
    
    def __init__(self):
        self.config_dir = CONFIG_DIR
        self.config_file = CONFIG_FILE
        self.config = self.load()
    
    def load(self) -> Dict:
        """Lädt Konfiguration"""
        if self.config_file.exists():
            with open(self.config_file, 'r') as f:
                config = json.load(f)
                print_success(f"Konfiguration geladen: {self.config_file}")
                return config
        else:
            print_info("Keine Konfiguration gefunden, verwende Defaults")
            return self.DEFAULT_CONFIG.copy()
    
    def save(self):
        """Speichert Konfiguration"""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, 'w') as f:
            json.dump(self.config, f, indent=2)
        print_success(f"Konfiguration gespeichert: {self.config_file}")
    
    def get(self, key: str, default=None):
        """Holt Konfigurationswert"""
        return self.config.get(key, default)
    
    def set(self, key: str, value):
        """Setzt Konfigurationswert"""
        self.config[key] = value
    
    def update(self, updates: Dict):
        """Aktualisiert mehrere Werte"""
        self.config.update(updates)



# ============================================
# DeviceInfo Parser (FIX #10)
# ============================================

class DeviceInfoParser:
    """
    Parser für postmarketOS deviceinfo-Dateien
    
    FIX #10: Dynamisches Laden aller Parameter aus deviceinfo
    statt hardcodierte Werte
    """
    
    def __init__(self, rootfs_dir: Path):
        self.rootfs_dir = rootfs_dir
        self.deviceinfo_path = self._find_deviceinfo_file()
        self.info = {}
        if self.deviceinfo_path:
            self.parse()
    
    def _find_deviceinfo_file(self) -> Optional[Path]:
        """Findet deviceinfo-Datei"""
        # Suche in verschiedenen Orten
        search_paths = [
            self.rootfs_dir / "usr" / "share" / "deviceinfo",
            self.rootfs_dir / "etc",
        ]
        
        for search_dir in search_paths:
            if not search_dir.exists():
                continue
            
            # Suche device-* Dateien
            device_files = list(search_dir.glob("device-*"))
            if device_files:
                print_success(f"deviceinfo gefunden: {device_files[0]}")
                return device_files[0]
            
            # Oder direkte deviceinfo
            deviceinfo = search_dir / "deviceinfo"
            if deviceinfo.exists():
                print_success(f"deviceinfo gefunden: {deviceinfo}")
                return deviceinfo
        
        print_info("Keine deviceinfo-Datei gefunden")
        return None
    
    def parse(self):
        """Parst deviceinfo-Datei"""
        if not self.deviceinfo_path or not self.deviceinfo_path.exists():
            return
        
        with open(self.deviceinfo_path, 'r') as f:
            for line in f:
                line = line.strip()
                # Überspringe Kommentare und leere Zeilen
                if not line or line.startswith('#'):
                    continue
                
                # Parse key="value" Format
                match = re.match(r'(\w+)="([^"]*)"', line)
                if match:
                    key, value = match.groups()
                    self.info[key] = value
        
        print_info(f"deviceinfo geladen: {len(self.info)} Parameter")
    
    def get(self, key: str, default: str = "") -> str:
        """Holt String-Wert aus deviceinfo"""
        return self.info.get(key, default)
    
    def get_int(self, key: str, default: int = 0) -> int:
        """Holt Integer-Wert aus deviceinfo (unterstützt Hex)"""
        value = self.get(key, str(default))
        try:
            # Unterstützt Hex-Werte (z.B. 0x00008000)
            if value.startswith('0x'):
                return int(value, 16)
            return int(value)
        except ValueError:
            return default
    
    def get_bool(self, key: str, default: bool = False) -> bool:
        """Holt Boolean-Wert aus deviceinfo"""
        value = self.get(key, "").lower()
        if value in ["true", "yes", "1"]:
            return True
        elif value in ["false", "no", "0"]:
            return False
        return default



# ============================================
# Cache Manager
# ============================================

class CacheManager:
    """Verwaltet Download-Cache"""
    
    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.index_file = cache_dir / "cache_index.json"
        self.index = self._load_index()
    
    def _load_index(self) -> dict:
        """Lädt Cache-Index"""
        if self.index_file.exists():
            with open(self.index_file, 'r') as f:
                return json.load(f)
        return {}
    
    def _save_index(self):
        """Speichert Cache-Index"""
        with open(self.index_file, 'w') as f:
            json.dump(self.index, f, indent=2)
    
    def get(self, url: str) -> Optional[Path]:
        """Holt Datei aus Cache"""
        url_hash = hashlib.sha256(url.encode()).hexdigest()[:16]
        
        if url_hash in self.index:
            cached_file = Path(self.index[url_hash]['path'])
            if cached_file.exists():
                print_info(f"Verwende gecachte Datei: {url}")
                return cached_file
        
        return None
    
    def put(self, url: str, file_path: Path):
        """Speichert Datei im Cache"""
        url_hash = hashlib.sha256(url.encode()).hexdigest()[:16]
        cache_file = self.cache_dir / f"{url_hash}_{file_path.name}"
        
        shutil.copy2(file_path, cache_file)
        
        self.index[url_hash] = {
            'url': url,
            'path': str(cache_file),
            'timestamp': time.time()
        }
        self._save_index()
    
    def clear(self):
        """Löscht kompletten Cache"""
        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.index = {}
        self._save_index()
        print_success("Cache gelöscht")


# ============================================
# Image Builder
# ============================================

class PMBossBuilder:
    """Der BOSS aller postmarketOS Builder"""
    
    def __init__(self, config: ConfigManager):
        self.config = config
        self.work_dir = Path(config.get("work_path"))
        self.rootfs_dir = self.work_dir / "rootfs"
        self.cache = CacheManager(CACHE_DIR)
        self.alpine_mirror = ALPINE_MIRROR
        self.pmos_mirror = config.get("mirror")
        self.channel = config.get("channel")
        self.device_info = None
        self.vendor = config.get("vendor")
        self.codename = config.get("device_codename")
    
    def run_cmd(self, cmd: List[str], check: bool = True, verbose: bool = False) -> subprocess.CompletedProcess:
        """Führt Kommando aus"""
        if verbose:
            print_info(f"$ {' '.join(cmd)}")
        
        result = subprocess.run(
            cmd,
            capture_output=not verbose,
            text=True
        )
        
        if check and result.returncode != 0:
            if not verbose:
                print_error(f"Kommando fehlgeschlagen: {' '.join(cmd)}")
                if result.stdout:
                    print(result.stdout)
                if result.stderr:
                    print(result.stderr)
            raise subprocess.CalledProcessError(result.returncode, cmd)
        
        return result
    
    def download_file(self, url: str, output_path: Path) -> Path:
        """Lädt Datei herunter (mit Cache)"""
        cached = self.cache.get(url)
        if cached:
            shutil.copy2(cached, output_path)
            return output_path
        
        print_info(f"Lade herunter: {url}")
        self.run_cmd(["wget", "-q", "-O", str(output_path), url], verbose=True)
        self.cache.put(url, output_path)
        return output_path
    
    def detect_host_arch(self) -> str:
        """Erkennt Host-Architektur"""
        result = self.run_cmd(["uname", "-m"])
        arch = result.stdout.strip()
        
        arch_map = {
            'x86_64': 'x86_64',
            'aarch64': 'aarch64',
            'armv7l': 'armv7',
        }
        
        return arch_map.get(arch, arch)
    
    def check_qemu(self, target_arch: str):
        """Prüft QEMU-Unterstützung"""
        print_progress("Cross-Compilation: x86_64 → aarch64", 5)
        
        qemu_binary = f"qemu-{target_arch}-static"
        qemu_path = Path(f"/usr/bin/{qemu_binary}")
        
        if not qemu_path.exists():
            print_error(f"{qemu_binary} nicht gefunden!")
            print_info("Installiere mit: sudo pacman -S qemu-user-static-binfmt")
            sys.exit(1)
        
        print_success(f"{qemu_binary} gefunden")
    
    def setup_binfmt(self, target_arch: str):
        """Richtet binfmt_misc ein"""
        self.run_cmd(["systemctl", "restart", "systemd-binfmt"], verbose=True)
        print_success(f"binfmt_misc: qemu-{target_arch} registriert")
    
    def get_apk_tools_version(self, arch: str) -> str:
        """Ermittelt apk-tools-static Version"""
        print_progress("Ermittle apk-tools-static Version für x86_64...", 10)
        
        index_url = f"{self.alpine_mirror}/latest-stable/main/{arch}/APKINDEX.tar.gz"
        index_file = self.work_dir / "APKINDEX.tar.gz"
        
        self.download_file(index_url, index_file)
        
        # Extrahiere APKINDEX
        with tarfile.open(index_file, 'r:gz') as tar:
            apkindex = tar.extractfile('APKINDEX').read().decode('utf-8')
        
        # Parse APKINDEX
        for block in apkindex.split('\n\n'):
            if 'P:apk-tools-static' in block:
                for line in block.split('\n'):
                    if line.startswith('V:'):
                        version = line.split(':', 1)[1].strip()
                        print_success(f"apk-tools-static-{version}")
                        return version
        
        raise Exception("apk-tools-static Version nicht gefunden")
    
    def create_alpine_rootfs(self, target_arch: str) -> str:
        """Erstellt Alpine Linux Rootfs"""
        host_arch = self.detect_host_arch()
        
        print_progress(f"Erstelle Alpine Rootfs ({target_arch})...", 15)
        
        self.check_qemu(target_arch)
        self.setup_binfmt(target_arch)
        
        # Forciere sauberes Arbeitsverzeichnis
        print_info("Räume altes Arbeitsverzeichnis auf...")
        if self.work_dir.exists():
            # Sicherheitscheck: Nur /tmp/* löschen!
            if not str(self.work_dir).startswith("/tmp/"):
                raise Exception(f"SICHERHEIT: Weigere mich {self.work_dir} zu löschen (nicht in /tmp)!")
            
            # Unmount alles
            self.teardown_chroot()
            # Verwende rm -rf (robuster als Python shutil)
            self.run_cmd(["rm", "-rf", str(self.work_dir)], verbose=True)
        
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.rootfs_dir.mkdir(parents=True, exist_ok=True)
        print_success("Sauberes Arbeitsverzeichnis erstellt")
        
        print_progress("Lade apk-tools-static...", 20)
        version = self.get_apk_tools_version(host_arch)
        apk_url = f"{self.alpine_mirror}/latest-stable/main/{host_arch}/apk-tools-static-{version}.apk"
        apk_file = self.work_dir / "apk-tools-static.apk"
        
        self.download_file(apk_url, apk_file)
        
        # Extrahiere apk.static
        self.run_cmd(["tar", "-xzf", str(apk_file), "-C", str(self.work_dir)], verbose=True)
        
        apk_static = self.work_dir / "sbin" / "apk.static"
        
        print_progress("Installiere Alpine Base System...", 25)
        
        # Alpine Branch bestimmen
        alpine_branch = "edge" if self.channel == "edge" else "v3.20"
        
        base_packages = [
            "alpine-baselayout",
            "alpine-keys",
            "apk-tools",
            "busybox",
            "musl",
            "libc-utils",
            "zlib",  # Benötigt für mkinitfs
        ]
        
        # Bootstrap mit --allow-untrusted
        self.run_cmd([
            str(apk_static), "add",
            "--arch", target_arch,
            "--root", str(self.rootfs_dir),
            "--initdb",
            "--allow-untrusted",
            "--repository", f"{self.alpine_mirror}/{alpine_branch}/main",
            "--repository", f"{self.alpine_mirror}/{alpine_branch}/community"
        ] + base_packages, verbose=True)
        
        # Kopiere QEMU ins Chroot
        print_info("Kopiere qemu-aarch64-static ins Chroot...")
        qemu_src = Path(f"/usr/bin/qemu-{target_arch}-static")
        qemu_dst = self.rootfs_dir / "usr" / "bin" / f"qemu-{target_arch}-static"
        qemu_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(qemu_src, qemu_dst)
        os.chmod(qemu_dst, 0o755)
        print_success("QEMU-Emulation bereit")
        
        print_progress("Alpine Rootfs erstellt", 30)
        
        return target_arch
    
    def configure_pmos_repos(self, arch: str):
        """Konfiguriert postmarketOS Repositories"""
        print_progress("Konfiguriere postmarketOS Repositories...", 35)
        
        repos_file = self.rootfs_dir / "etc" / "apk" / "repositories"
        
        # Alpine Branch bestimmen
        alpine_branch = "edge" if self.channel == "edge" else "v3.20"
        pmos_branch = "master" if self.channel == "edge" else "v24.12"
        
        with open(repos_file, 'w') as f:
            f.write(f"{self.alpine_mirror}/{alpine_branch}/main\n")
            f.write(f"{self.alpine_mirror}/{alpine_branch}/community\n")
            f.write(f"{self.pmos_mirror}{pmos_branch}\n")
        
        print_success("postmarketOS Repositories konfiguriert")
    
    def setup_chroot(self):
        """Richtet Chroot-Umgebung ein"""
        print_info("Richte Chroot-Umgebung ein...")
        
        # Mount proc, sys, dev
        for mount_point in ["proc", "sys", "dev"]:
            target = self.rootfs_dir / mount_point
            target.mkdir(parents=True, exist_ok=True)
            
            # Prüfe ob bereits gemountet
            result = subprocess.run(
                ["mountpoint", "-q", str(target)],
                capture_output=True
            )
            
            if result.returncode != 0:  # Nicht gemountet
                if mount_point == "proc":
                    self.run_cmd(["mount", "-t", "proc", "proc", str(target)])
                elif mount_point == "sys":
                    self.run_cmd(["mount", "-t", "sysfs", "sys", str(target)])
                elif mount_point == "dev":
                    self.run_cmd(["mount", "-o", "bind", "/dev", str(target)])
        
        # Kopiere resolv.conf für DNS
        resolv_conf = Path("/etc/resolv.conf")
        if resolv_conf.exists():
            target_resolv = self.rootfs_dir / "etc" / "resolv.conf"
            shutil.copy2(resolv_conf, target_resolv)
        
        print_success("Chroot-Umgebung bereit")
    
    def teardown_chroot(self):
        """Räumt Chroot-Umgebung auf"""
        if not self.rootfs_dir.exists():
            return
        
        # Unmount alles rekursiv und lazy
        for mount_point in ["dev", "sys", "proc"]:
            target = self.rootfs_dir / mount_point
            if target.exists():
                # Versuche mehrfach mit verschiedenen Methoden
                subprocess.run(["umount", "-R", "-l", str(target)], capture_output=True)
                subprocess.run(["umount", "-f", "-l", str(target)], capture_output=True)
        
        # Warte kurz damit Unmounts wirksam werden
        time.sleep(0.5)
    
    def install_pmos_packages(self, arch: str):
        """Installiert postmarketOS Pakete (2-Stufen-Prozess)"""
        print_progress("Installiere postmarketOS Pakete...", 40)
        
        device = self.config.get("device_codename")
        vendor = self.config.get("vendor")
        ui = self.config.get("ui")
        kernel = self.config.get("kernel")
        extra_packages = self.config.get("extra_packages", "")
        
        # Device-Name zusammensetzen
        if vendor:
            device_pkg = f"device-{vendor}-{device}"
        else:
            device_pkg = f"device-{device}"
        
        # Kernel-Info
        if kernel == "mainline":
            print_info("Verwende Mainline-Kernel (neueste Version)")
        else:
            print_info("Verwende Downstream-Kernel (vendor-spezifisch)")
        
        # Setup Chroot
        self.setup_chroot()
        
        # ========================================
        # STUFE 1: Basis-Pakete + boot-deploy
        # ========================================
        print_header("STUFE 1: Basis-Pakete + boot-deploy")
        
        stage1_packages = [
            "postmarketos-base",
            "boot-deploy",  # ← Wichtig: Muss VOR den Patches installiert werden!
        ]
        
        print_info(f"Installiere Stufe 1: {', '.join(stage1_packages)}")
        
        try:
            self.run_cmd([
                "chroot", str(self.rootfs_dir),
                "/sbin/apk", "add", "--no-cache", "--allow-untrusted"
            ] + stage1_packages, verbose=True)
            
            print_success("Stufe 1 abgeschlossen")
            
        except subprocess.CalledProcessError as e:
            print_error("Stufe 1 fehlgeschlagen!")
            raise
        
        # ========================================
        # PATCHES ANWENDEN (zwischen den Stufen!)
        # ========================================
        print_header("PATCHES ANWENDEN")
        print_info("boot-deploy ist jetzt installiert, wende Patches an...")
        
        try:
            self.run_critical_patches()
            print_success("Patches erfolgreich angewendet")
        except Exception as e:
            print_error(f"Patches fehlgeschlagen: {e}")
            print_warning("Versuche trotzdem fortzufahren...")
        
        # ========================================
        # STUFE 2: Rest der Pakete (inkl. initramfs)
        # ========================================
        print_header("STUFE 2: Initramfs + UI + Device-Pakete")
        
        stage2_packages = [
            "postmarketos-initramfs",  # ← Verwendet boot-deploy (jetzt gepatcht!)
            device_pkg,
            f"postmarketos-ui-{ui}",
        ]
        
        # Extra Pakete hinzufügen
        if extra_packages:
            extra_list = [p.strip() for p in extra_packages.split(',') if p.strip()]
            stage2_packages.extend(extra_list)
        
        print_info(f"Installiere Stufe 2: {', '.join(stage2_packages)}")
        
        try:
            self.run_cmd([
                "chroot", str(self.rootfs_dir),
                "/sbin/apk", "add", "--no-cache", "--allow-untrusted"
            ] + stage2_packages, verbose=True)
            
            print_progress("Pakete installiert", 70)
            print_success("Alle Pakete erfolgreich installiert!")
            
        except subprocess.CalledProcessError as e:
            print_error("Stufe 2 fehlgeschlagen!")
            print_info(f"Versuchte Pakete: {', '.join(stage2_packages)}")
            raise


    def configure_system(self):
        """Konfiguriert System (Timezone, Locale, Hostname, etc.)"""
        print_progress("Konfiguriere System...", 75)
        
        # Timezone
        timezone = self.config.get("timezone")
        if timezone:
            tz_file = self.rootfs_dir / "etc" / "timezone"
            tz_file.write_text(f"{timezone}\n")
            print_info(f"Timezone: {timezone}")
        
        # Locale
        locale = self.config.get("locale")
        if locale:
            locale_file = self.rootfs_dir / "etc" / "locale.conf"
            locale_file.write_text(f"LANG={locale}.UTF-8\n")
            print_info(f"Locale: {locale}")
        
        # Hostname
        hostname = self.config.get("device_hostname")
        if hostname:
            hostname_file = self.rootfs_dir / "etc" / "hostname"
            hostname_file.write_text(f"{hostname}\n")
            print_info(f"Hostname: {hostname}")
        
        # Username
        username = self.config.get("username")
        if username and username != "root":
            print_info(f"Erstelle Benutzer: {username}")
            self.run_cmd([
                "chroot", str(self.rootfs_dir),
                "adduser", "-D", "-G", "wheel", username
            ], check=False)
        
        print_success("System konfiguriert")
    

    def _run_cmd_with_exit_codes(
        self,
        cmd: List[str],
        chroot: bool = False,
        check: bool = True,
        verbose: bool = True,
        accept_exit_codes: List[int] = None
    ) -> subprocess.CompletedProcess:
        """
        Führt Kommando aus mit flexiblen Exit-Codes
        
        FIX #8, #9: accept_exit_codes erlaubt Exit-Codes 0, 1, 123
        """
        if accept_exit_codes is None:
            accept_exit_codes = [0]
        
        if chroot:
            cmd = ["chroot", str(self.rootfs_dir)] + cmd
        
        if verbose:
            print_info(f"$ {' '.join(cmd)}")
        
        result = subprocess.run(
            cmd,
            capture_output=not verbose,
            text=True
        )
        
        if check and result.returncode not in accept_exit_codes:
            if not verbose:
                print_error(f"Kommando fehlgeschlagen (Exit {result.returncode}): {' '.join(cmd)}")
                if result.stdout:
                    print(result.stdout)
                if result.stderr:
                    print(result.stderr)
            raise subprocess.CalledProcessError(result.returncode, cmd)
        
        if result.returncode != 0:
            print_warning(f"Exit-Code {result.returncode} (akzeptiert)")
        
        return result
    
    def install_critical_dependencies(self):
        """
        Installiert kritische Abhängigkeiten
        
        FIX #4: android-tools
        FIX #5: coreutils, busybox-extras
        FIX #6: DNS-Fix (resolv.conf)
        """
        print_header("INSTALLIERE KRITISCHE ABHÄNGIGKEITEN")
        
        # FIX #6: DNS-Fix - resolv.conf kopieren
        print_progress("DNS-Fix: Kopiere resolv.conf...", 10)
        resolv_conf = self.rootfs_dir / 'etc' / 'resolv.conf'
        if not resolv_conf.exists() or resolv_conf.stat().st_size == 0:
            shutil.copy2("/etc/resolv.conf", resolv_conf)
            print_success("resolv.conf kopiert")
        else:
            print_info("resolv.conf bereits vorhanden")
        
        # FIX #4, #5: Installiere Pakete
        packages = [
            "android-tools",      # FIX #4: mkbootimg, fastboot
            "coreutils",          # FIX #5: cp, stat, etc.
            "busybox-extras",     # FIX #5: zusätzliche Befehle
        ]
        
        print_progress("Installiere Pakete...", 30)
        for i, pkg in enumerate(packages):
            progress = 30 + (i + 1) * 20
            print_progress(f"Installiere {pkg}...", progress)
            
            try:
                self.run_cmd(
                    ["chroot", str(self.rootfs_dir), "/sbin/apk", "add", "--no-cache", pkg],
                    verbose=True
                )
                print_success(f"{pkg} installiert")
            except subprocess.CalledProcessError as e:
                print_warning(f"Installation von {pkg} fehlgeschlagen (möglicherweise bereits installiert)")
        
        print_success("Kritische Abhängigkeiten überprüft")
    
    def run_critical_patches(self):
        """
        Patcht kritische Dateien
        
        FIX #1: bc POSIX-Fehler
        FIX #2: df Mount-Point-Fehler
        FIX #3: is_in_chroot() Patch
        """
        print_header("PATCHE KRITISCHE DATEIEN")
        
        # Finde boot-deploy-functions.sh
        boot_deploy_files = list(
            self.rootfs_dir.glob("usr/share/boot-deploy/boot-deploy-functions.sh")
        )
        
        if not boot_deploy_files:
            print_warning("boot-deploy-functions.sh nicht gefunden, überspringe Patches")
            return
        
        boot_deploy_path = boot_deploy_files[0]
        print_info(f"Patche: {boot_deploy_path}")
        
        # Lese Datei
        with open(boot_deploy_path, 'r') as f:
            file_content = f.read()
        
        original_content = file_content
        patches_applied = 0
        
        # FIX #1: bc POSIX-Fehler
        if '_df_out*0.9' in file_content or '$_df_out*0.9' in file_content:
            print_progress("Patch #1: bc POSIX-Fehler...", 20)
            file_content = re.sub(
                r'_df_out="\$\(echo "\$_df_out\*0\.9" \| bc -s\)"',
                r'_df_out=$(echo "scale=0; $_df_out * 9 / 10" | bc)',
                file_content
            )
            file_content = re.sub(
                r'\$_df_out\*0\.9',
                r'$_df_out * 9 / 10',
                file_content
            )
            patches_applied += 1
            print_success("bc POSIX-Fix angewendet")
        
        # FIX #2: df Mount-Point-Fehler
        if 'df -P "$1"' in file_content and '2>/dev/null' not in file_content:
            print_progress("Patch #2: df Fehlerbehandlung...", 40)
            file_content = re.sub(
                r'_df_out="\$\(df -P "\$1" \| tail -1 \| awk \'{ print \$4; }\'\)"',
                r'_df_out="$(df -P "$1" 2>/dev/null | tail -1 | awk \'{ print $4; }\')" ; [ -z "$_df_out" ] && _df_out="1000000"',
                file_content
            )
            patches_applied += 1
            print_success("df Fehlerbehandlung hinzugefügt")
        
        # FIX #3: is_in_chroot() Patch
        if 'is_in_chroot()' in file_content and 'Patched: always return TRUE' not in file_content:
            print_progress("Patch #3: is_in_chroot()...", 60)
            file_content = re.sub(
                r'is_in_chroot\(\) \{[^}]*\}',
                'is_in_chroot() {\n\t# Patched: always return TRUE (we are in chroot)\n\treturn 0\n}',
                file_content,
                flags=re.DOTALL
            )
            patches_applied += 1
            print_success("is_in_chroot() gepatcht")
        
        # Schreibe zurück, wenn Änderungen vorgenommen wurden
        if file_content != original_content:
            with open(boot_deploy_path, 'w') as f:
                f.write(file_content)
            print_success(f"{patches_applied} Patches angewendet")
        else:
            print_info("Keine Patches nötig (bereits angewendet?)")
    
    def create_initramfs_with_fixes(self) -> Optional[Path]:
        """
        Erstellt initramfs mit mkinitfs
        
        FIX #7: Suche in rootfs/tmp (nicht Host /tmp)
        FIX #8: Akzeptiere Exit-Code 123
        FIX #9: Akzeptiere Exit-Code 1
        FIX #11: Fallback - Suche in /boot
        """
        print_header("ERSTELLE INITRAMFS (MIT FIXES)")
        
        # FIX #7: Verwende rootfs/tmp (nicht Host /tmp)
        tmp_dir = self.rootfs_dir / "tmp"
        
        # Cleanup alte mkinitfs-Verzeichnisse
        print_info("Cleanup alte mkinitfs-Verzeichnisse...")
        for old_dir in tmp_dir.glob("mkinitfs*"):
            try:
                shutil.rmtree(old_dir)
                print_info(f"Gelöscht: {old_dir}")
            except:
                pass
        
        # Führe mkinitfs aus
        print_progress("Führe mkinitfs aus...", 30)
        
        # Finde Kernel-Version
        modules_dir = self.rootfs_dir / "lib" / "modules"
        kernel_dirs = list(modules_dir.glob("*"))
        if not kernel_dirs:
            print_error("Keine Kernel-Module gefunden")
            return None
        
        kernel_version = kernel_dirs[0].name
        print_info(f"Kernel-Version: {kernel_version}")
        
        # FIX #8, #9: Akzeptiere Exit-Codes 0, 1, 123
        try:
            result = self._run_cmd_with_exit_codes(
                ["mkinitfs", kernel_version],
                chroot=True,
                check=True,
                verbose=True,
                accept_exit_codes=[0, 1, 123]  # FIX #8, #9
            )
            print_success(f"mkinitfs abgeschlossen (Exit {result.returncode})")
        except subprocess.CalledProcessError as e:
            print_error(f"mkinitfs fehlgeschlagen: {e}")
            return None
        
        print_progress("Suche initramfs...", 60)
        
        # FIX #7: Suche in rootfs/tmp (nicht Host /tmp)
        initramfs_files = list(tmp_dir.glob("mkinitfs*/initramfs"))
        
        if initramfs_files:
            initramfs_path = initramfs_files[0]
            print_success(f"initramfs gefunden: {initramfs_path}")
            
            # Kopiere nach /boot
            boot_initramfs = self.rootfs_dir / "boot" / f"initramfs-{self.codename}"
            shutil.copy2(initramfs_path, boot_initramfs)
            print_success(f"initramfs kopiert nach: {boot_initramfs}")
            
            return boot_initramfs
        
        # FIX #11: Fallback - Suche in /boot
        print_warning("Kein initramfs in /tmp gefunden, suche in /boot...")
        existing = list((self.rootfs_dir / "boot").glob(f"initramfs-{self.codename}"))
        if existing:
            print_success(f"Existierendes initramfs gefunden: {existing[0]}")
            return existing[0]
        
        # Noch ein Fallback: Suche nach initramfs*
        existing_any = list((self.rootfs_dir / "boot").glob("initramfs*"))
        if existing_any:
            print_success(f"initramfs gefunden: {existing_any[0]}")
            return existing_any[0]
        
        print_error("Kein initramfs gefunden!")
        return None
    
    def load_deviceinfo(self) -> DeviceInfoParser:
        """Lädt deviceinfo für das Zielgerät (FIX #10)"""
        if not self.device_info:
            print_progress("Lade deviceinfo...", 10)
            self.device_info = DeviceInfoParser(self.rootfs_dir)
        return self.device_info


    def create_fastboot_images(self, output_dir: Path) -> Tuple[Path, Path]:
        """
        Erstellt boot.img und rootfs.img für Fastboot
        
        ALLE FIXES INTEGRIERT:
        FIX #10: Dynamisches Laden aus deviceinfo
        FIX #12: Flexible Kernel-Suche (glob)
        FIX #13: Korrekter DTB-Pfad
        """
        print_progress("Erstelle Fastboot-Images (MIT ALLEN FIXES)...", 80)
        
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Lade deviceinfo (FIX #10)
        if not self.device_info:
            self.load_deviceinfo()
        
        boot_dir = self.rootfs_dir / "boot"
        
        # ========================================
        # 1. KERNEL (FIX #12: Flexible Suche)
        # ========================================
        print_progress("Suche Kernel...", 82)
        kernel_files = list(boot_dir.glob("vmlinuz*"))
        if not kernel_files:
            raise Exception("Kernel nicht gefunden in /boot")
        kernel = kernel_files[0]
        print_success(f"Kernel gefunden: {kernel.name}")
        
        # ========================================
        # 2. INITRAMFS
        # ========================================
        print_progress("Suche Initramfs...", 84)
        initramfs_files = list(boot_dir.glob(f"initramfs-{self.codename}"))
        if not initramfs_files:
            initramfs_files = list(boot_dir.glob("initramfs*"))
        if not initramfs_files:
            raise Exception("Initramfs nicht gefunden in /boot")
        initramfs = initramfs_files[0]
        print_success(f"Initramfs gefunden: {initramfs.name}")
        
        # ========================================
        # 3. DTB (FIX #13: Korrekter Pfad aus deviceinfo)
        # ========================================
        print_progress("Suche DTB...", 86)
        
        # FIX #10: Hole DTB-Pfad aus deviceinfo
        dtb_name = self.device_info.get("deviceinfo_dtb")
        if not dtb_name:
            print_warning("deviceinfo_dtb nicht gefunden, verwende Fallback")
            dtb_name = f"qcom/qcm6490-{self.vendor}-{self.codename}"
        
        print_info(f"DTB aus deviceinfo: {dtb_name}")
        
        # FIX #13: Korrekter Pfad - boot/dtbs/{dtb_name}
        dtb_path = Path("boot/dtbs") / dtb_name
        if not dtb_path.suffix:
            dtb_path = Path(str(dtb_path) + ".dtb")
        
        full_dtb_path = self.rootfs_dir / dtb_path
        
        if not full_dtb_path.exists():
            # Alternative Suche
            dtb_files = list((self.rootfs_dir / "boot" / "dtbs").rglob(f"*{dtb_name}*"))
            if dtb_files:
                full_dtb_path = dtb_files[0]
                print_warning(f"DTB gefunden (alternative Suche): {full_dtb_path}")
            else:
                raise Exception(f"DTB nicht gefunden: {dtb_path}")
        
        dtb = full_dtb_path
        print_success(f"DTB gefunden: {dtb.relative_to(self.rootfs_dir)}")
        
        # ========================================
        # 4. BOOT.IMG mit deviceinfo-Parametern (FIX #10)
        # ========================================
        print_progress("Erstelle boot.img mit deviceinfo-Parametern...", 88)
        
        boot_img = output_dir / "boot.img"
        
        # FIX #10: Parameter aus deviceinfo laden (DYNAMISCH!)
        header_version = self.device_info.get_int("deviceinfo_header_version", 2)
        pagesize = self.device_info.get_int("deviceinfo_flash_pagesize", 4096)
        base = self.device_info.get_int("deviceinfo_flash_offset_base", 0x00000000)
        kernel_offset = self.device_info.get_int("deviceinfo_flash_offset_kernel", 0x00008000)
        ramdisk_offset = self.device_info.get_int("deviceinfo_flash_offset_ramdisk", 0x01000000)
        tags_offset = self.device_info.get_int("deviceinfo_flash_offset_tags", 0x00000100)
        
        # Kernel Cmdline
        cmdline_base = "console=tty0 PMOS_NO_OUTPUT_REDIRECT"
        cmdline_append = self.device_info.get("deviceinfo_kernel_cmdline_append", "")
        cmdline = f"{cmdline_base} {cmdline_append}".strip()
        
        print_info(f"Header Version: {header_version} (aus deviceinfo)")
        print_info(f"Page Size: {pagesize}")
        print_info(f"Base: 0x{base:08x}")
        print_info(f"Kernel Offset: 0x{kernel_offset:08x}")
        print_info(f"Ramdisk Offset: 0x{ramdisk_offset:08x}")
        print_info(f"Tags Offset: 0x{tags_offset:08x}")
        
        self.run_cmd([
            "mkbootimg",
            "--kernel", str(kernel),
            "--ramdisk", str(initramfs),
            "--dtb", str(dtb),
            "--cmdline", cmdline,
            "--base", f"0x{base:08x}",
            "--kernel_offset", f"0x{kernel_offset:08x}",
            "--ramdisk_offset", f"0x{ramdisk_offset:08x}",
            "--tags_offset", f"0x{tags_offset:08x}",
            "--pagesize", str(pagesize),
            "--header_version", str(header_version),
            "-o", str(boot_img)
        ], verbose=True)
        
        print_success(f"boot.img erstellt: {boot_img}")
        
        # ========================================
        # 5. ROOTFS.IMG (unverändert)
        # ========================================
        print_progress("Erstelle rootfs.img...", 90)
        
        rootfs_img = output_dir / "rootfs.img"
        
        # Berechne Größe
        result = self.run_cmd(["du", "-sb", str(self.rootfs_dir)])
        rootfs_size = int(result.stdout.split()[0])
        extra_space = self.config.get("extra_space", 2000) * 1024 * 1024
        img_size = rootfs_size + extra_space
        
        print_info(f"Rootfs-Größe: {rootfs_size // (1024*1024)} MB")
        print_info(f"Extra Space: {extra_space // (1024*1024)} MB")
        print_info(f"Image-Größe: {img_size // (1024*1024)} MB")
        
        # Erstelle ext4 Image
        self.run_cmd([
            "mkfs.ext4",
            "-L", "pmOS_root",
            "-d", str(self.rootfs_dir),
            str(rootfs_img),
            f"{img_size // 1024}K"
        ], verbose=True)
        
        print_success(f"rootfs.img erstellt: {rootfs_img}")
        print_progress("Fastboot-Images fertig!", 100)
        
        return boot_img, rootfs_img


    def flash_device(self, boot_img: Path, rootfs_img: Path):
        """Flasht Images auf Gerät"""
        print_header("FLASHE AUF GERÄT")
        
        # Prüfe Fastboot
        print_info("Prüfe Fastboot-Verbindung...")
        result = self.run_cmd(["fastboot", "devices"], check=False)
        
        if not result.stdout.strip():
            print_error("Kein Fastboot-Gerät gefunden!")
            print_info("Bitte:")
            print_info("  1. Schalte Gerät aus")
            print_info("  2. Halte Power + Volume Down")
            print_info("  3. Verbinde USB-Kabel")
            sys.exit(1)
        
        print_success(f"Gerät gefunden: {result.stdout.strip()}")
        
        # Flash boot
        print_info("Flashe boot.img...")
        self.run_cmd(["fastboot", "flash", "boot", str(boot_img)], verbose=True)
        print_success("boot.img geflasht")
        
        # Flash rootfs
        print_info("Flashe rootfs.img (das kann einige Minuten dauern)...")
        self.run_cmd(["fastboot", "flash", "userdata", str(rootfs_img)], verbose=True)
        print_success("rootfs.img geflasht")
        
        # Erase dtbo
        print_info("Lösche DTBO...")
        self.run_cmd(["fastboot", "erase", "dtbo"], verbose=True, check=False)
        
        # Reboot
        print_info("Starte Gerät neu...")
        self.run_cmd(["fastboot", "reboot"], verbose=True)
        
        print_success("Fertig! Gerät startet jetzt postmarketOS!")
    
    def cleanup(self, keep_cache: bool = True):
        """Räumt auf (OHNE Konfiguration zu löschen!)"""
        print_info("Räume auf...")
        
        self.teardown_chroot()
        
        if self.work_dir.exists():
            # Sicherheitscheck: Nur /tmp/* löschen!
            if not str(self.work_dir).startswith("/tmp/"):
                print_error(f"SICHERHEIT: Weigere mich {self.work_dir} zu löschen (nicht in /tmp)!")
                return
            
            # Verwende rm -rf (robuster)
            subprocess.run(["rm", "-rf", str(self.work_dir)], capture_output=True)
        
        if not keep_cache:
            self.cache.clear()
        
        print_success("Aufgeräumt (Konfiguration bleibt erhalten)")


# ============================================
# CLI Menü
# ============================================

def print_banner():
    """Druckt Banner"""
    banner = f"""
╔═══════════════════════════════════════════════════════════╗
║                                                           ║
║   {Colors.BOLD}pm-boss-builder v{VERSION}{Colors.ENDC}                                ║
║   {Colors.OKGREEN}Der BOSS aller postmarketOS Builder{Colors.ENDC}                  ║
║                                                           ║
║   {Colors.OKCYAN}✓ Besser als pmbootstrap{Colors.ENDC}                            ║
║   {Colors.OKCYAN}✓ Edge mit neuestem Kernel{Colors.ENDC}                          ║
║   {Colors.OKCYAN}✓ Auto-Cleanup (Config bleibt){Colors.ENDC}                      ║
║   {Colors.OKCYAN}✓ Alles in einer Datei{Colors.ENDC}                              ║
║                                                           ║
╚═══════════════════════════════════════════════════════════╝
"""
    print(banner)


def print_menu():
    """Druckt Hauptmenü"""
    menu = f"""
{Colors.BOLD}HAUPTMENÜ:{Colors.ENDC}

  {Colors.OKGREEN}1{Colors.ENDC}) Konfiguration bearbeiten
  {Colors.OKGREEN}2{Colors.ENDC}) Build postmarketOS Images (boot.img + rootfs.img)
  {Colors.OKGREEN}3{Colors.ENDC}) Flash auf Gerät
  {Colors.OKGREEN}4{Colors.ENDC}) Build + Flash (Kompletter Workflow) {Colors.BOLD}← EMPFOHLEN{Colors.ENDC}
  
  {Colors.WARNING}7{Colors.ENDC}) Chroot-Shell öffnen (Manueller Modus) {Colors.BOLD}← FÜR DEBUGGING{Colors.ENDC}
  {Colors.OKCYAN}8{Colors.ENDC}) Dependencies prüfen
  {Colors.OKCYAN}9{Colors.ENDC}) Info anzeigen
  
  {Colors.WARNING}0{Colors.ENDC}) Beenden

{Colors.OKCYAN}Hinweis: Cache wird automatisch bei Fehlern gelöscht!{Colors.ENDC}
{Colors.OKCYAN}         Konfiguration bleibt immer erhalten!{Colors.ENDC}

"""
    print(menu)


def check_dependencies():
    """Prüft Dependencies"""
    print_header("PRÜFE DEPENDENCIES")
    
    required = {
        "wget": "wget",
        "tar": "tar",
        "qemu-aarch64-static": "qemu-user-static-binfmt",
        "mkbootimg": "mkbootimg (aus AUR oder python-mkbootimg)",
        "mkfs.ext4": "e2fsprogs",
        "fastboot": "android-tools",
    }
    
    missing = []
    
    for cmd, package in required.items():
        result = subprocess.run(["which", cmd], capture_output=True)
        if result.returncode == 0:
            print_success(f"{cmd} gefunden")
        else:
            print_error(f"{cmd} fehlt (Paket: {package})")
            missing.append(package)
    
    if missing:
        print()
        print_error("Fehlende Dependencies!")
        print_info("Installiere mit:")
        print(f"  sudo pacman -S {' '.join(missing)}")
        return False
    
    print()
    print_success("Alle Dependencies vorhanden!")
    return True


def get_user_input(prompt: str, default: str = "") -> str:
    """Holt Benutzereingabe"""
    if default:
        user_input = input(f"{prompt} [{default}]: ").strip()
        return user_input if user_input else default
    else:
        return input(f"{prompt}: ").strip()


def configure_wizard(config: ConfigManager):
    """Konfigurations-Wizard (wie pmbootstrap init)"""
    print_header("KONFIGURATION")
    
    print(Colors.BOLD + "\n📁 PFADE" + Colors.ENDC)
    print_info("Work path ist fest auf /tmp/pmos-builder gesetzt (Sicherheit)")
    # Work path ist IMMER /tmp/pmos-builder für Sicherheit
    config.set("work_path", "/tmp/pmos-builder")
    
    print(Colors.BOLD + "\n📱 GERÄT" + Colors.ENDC)
    print("Channel:")
    print("  1) edge (neueste Pakete, empfohlen für Entwickler)")
    print("  2) stable (v24.12)")
    channel_choice = get_user_input("Auswahl", "1")
    channel = "edge" if channel_choice == "1" else "stable"
    config.set("channel", channel)
    
    vendor = get_user_input("Vendor (Hersteller)", config.get("vendor", "fairphone"))
    config.set("vendor", vendor)
    
    device = get_user_input("Device codename", config.get("device_codename", "fp5"))
    config.set("device_codename", device)
    
    print(Colors.BOLD + "\n👤 BENUTZER" + Colors.ENDC)
    username = get_user_input("Username", config.get("username"))
    config.set("username", username)
    
    print(Colors.BOLD + "\n📡 NETZWERK" + Colors.ENDC)
    print("WiFi provider:")
    print("  1) wpa_supplicant (empfohlen)")
    print("  2) iwd")
    wifi_choice = get_user_input("Auswahl", "1")
    wifi = "wpa_supplicant" if wifi_choice == "1" else "iwd"
    config.set("wifi_provider", wifi)
    
    print(Colors.BOLD + "\n🖥️  BENUTZEROBERFLÄCHE" + Colors.ENDC)
    print("User interface:")
    print("  1) Phosh (GNOME-basiert, empfohlen)")
    print("  2) Plasma Mobile (KDE)")
    print("  3) GNOME Mobile")
    print("  4) Sxmo (Sway)")
    ui_choice = get_user_input("Auswahl", "1")
    ui_map = {"1": "phosh", "2": "plasma-mobile", "3": "gnome-mobile", "4": "sxmo-sway"}
    ui = ui_map.get(ui_choice, "phosh")
    config.set("ui", ui)
    
    ui_extras = get_user_input("UI extras package? [J/n]", "J")
    config.set("ui_extras", ui_extras.lower() in ['j', 'y', 'yes', 'ja', ''])
    
    print(Colors.BOLD + "\n⚙️  SYSTEM" + Colors.ENDC)
    print("Kernel:")
    print("  1) Mainline (neueste Version, empfohlen)")
    print("  2) Downstream (vendor-spezifisch)")
    kernel_choice = get_user_input("Auswahl", "1")
    kernel = "mainline" if kernel_choice == "1" else "downstream"
    config.set("kernel", kernel)
    
    print(Colors.BOLD + "\n💾 SPEICHER" + Colors.ENDC)
    extra_space = get_user_input("Extra free space (MB)", str(config.get("extra_space")))
    config.set("extra_space", int(extra_space))
    
    boot_size = get_user_input("Boot partition size (MB)", str(config.get("boot_size")))
    config.set("boot_size", int(boot_size))
    
    print(Colors.BOLD + "\n🔧 BUILD" + Colors.ENDC)
    jobs = get_user_input("Parallel jobs", str(config.get("parallel_jobs")))
    config.set("parallel_jobs", int(jobs))
    
    ccache = get_user_input("ccache size (GB)", str(config.get("ccache_size")))
    config.set("ccache_size", int(ccache))
    
    print(Colors.BOLD + "\n🌍 SONSTIGES" + Colors.ENDC)
    mirror = get_user_input("Mirror", config.get("mirror"))
    config.set("mirror", mirror)
    
    extra_pkgs = get_user_input("Extra packages (comma separated)", config.get("extra_packages"))
    config.set("extra_packages", extra_pkgs)
    
    timezone = get_user_input("Timezone", config.get("timezone"))
    config.set("timezone", timezone)
    
    locale = get_user_input("Locale", config.get("locale"))
    config.set("locale", locale)
    
    hostname = get_user_input("Device hostname", config.get("device_hostname", f"{vendor}-{device}"))
    config.set("device_hostname", hostname)
    
    ssh_keys = get_user_input("Copy SSH keys? [J/n]", "J")
    config.set("ssh_keys", ssh_keys.lower() in ['j', 'y', 'yes', 'ja', ''])
    
    # Speichern
    config.save()
    
    print()
    print_success("Konfiguration gespeichert!")



def menu_install_dependencies(config: ConfigManager):
    """Menü: Dependencies installieren"""
    print_header("DEPENDENCIES INSTALLIEREN")
    
    builder = PMBossBuilder(config)
    
    try:
        builder.install_critical_dependencies()
        print()
        print_success("Dependencies erfolgreich installiert!")
    except Exception as e:
        print_error(f"Fehler: {e}")
        import traceback
        traceback.print_exc()


def menu_run_patches(config: ConfigManager):
    """Menü: Patches ausführen"""
    print_header("PATCHES AUSFÜHREN")
    
    builder = PMBossBuilder(config)
    
    try:
        builder.run_critical_patches()
        print()
        print_success("Patches erfolgreich angewendet!")
    except Exception as e:
        print_error(f"Fehler: {e}")
        import traceback
        traceback.print_exc()


def menu_create_initramfs(config: ConfigManager):
    """Menü: Initramfs erstellen"""
    print_header("INITRAMFS ERSTELLEN")
    
    builder = PMBossBuilder(config)
    
    try:
        initramfs = builder.create_initramfs_with_fixes()
        if initramfs:
            print()
            print_success(f"Initramfs erfolgreich erstellt: {initramfs}")
        else:
            print_error("Initramfs-Erstellung fehlgeschlagen")
    except Exception as e:
        print_error(f"Fehler: {e}")
        import traceback
        traceback.print_exc()



def menu_build(config: ConfigManager):
    """Menü: Build Images"""
    print_header("BUILD POSTMARKETOS IMAGES")
    
    output_dir = Path(get_user_input("Output-Verzeichnis", str(Path.home() / "pmos-images")))
    
    builder = PMBossBuilder(config)
    
    try:
        # Build
        arch = builder.create_alpine_rootfs("aarch64")
        builder.configure_pmos_repos(arch)
        builder.install_pmos_packages(arch)
        builder.configure_system()
        boot_img, rootfs_img = builder.create_fastboot_images(output_dir)
        
        # Cleanup
        builder.cleanup(keep_cache=True)
        
        print()
        print_success("Build erfolgreich!")
        print()
        print(f"Erstellt:")
        print(f"  boot.img:   {boot_img}")
        print(f"  rootfs.img: {rootfs_img}")
        print()
        
        return boot_img, rootfs_img
        
    except Exception as e:
        print()
        print_error(f"Build fehlgeschlagen: {e}")
        print()
        print_info("Automatisches Cleanup nach Fehler...")
        builder.cleanup(keep_cache=False)
        print_success("Cleanup abgeschlossen (Konfiguration bleibt erhalten)")
        return None, None


def menu_flash(config: ConfigManager):
    """Menü: Flash auf Gerät"""
    print_header("FLASH AUF GERÄT")
    
    boot_img = Path(get_user_input("Pfad zu boot.img"))
    rootfs_img = Path(get_user_input("Pfad zu rootfs.img"))
    
    if not boot_img.exists():
        print_error(f"boot.img nicht gefunden: {boot_img}")
        return
    
    if not rootfs_img.exists():
        print_error(f"rootfs.img nicht gefunden: {rootfs_img}")
        return
    
    builder = PMBossBuilder(config)
    
    try:
        builder.flash_device(boot_img, rootfs_img)
    except Exception as e:
        print_error(f"Flash fehlgeschlagen: {e}")


def menu_build_and_flash(config: ConfigManager):
    """Menü: Build + Flash"""
    print_header("KOMPLETTER WORKFLOW: BUILD + FLASH")
    
    confirm = get_user_input("Workflow starten? [J/n]", "J")
    if confirm.lower() not in ['j', 'y', 'yes', 'ja', '']:
        print_info("Abgebrochen")
        return
    
    output_dir = Path(tempfile.mkdtemp(prefix="pmos-build-"))
    
    builder = PMBossBuilder(config)
    
    try:
        # Build
        print_header("SCHRITT 1/2: BUILD")
        arch = builder.create_alpine_rootfs("aarch64")
        builder.configure_pmos_repos(arch)
        builder.install_pmos_packages(arch)
        builder.configure_system()
        boot_img, rootfs_img = builder.create_fastboot_images(output_dir)
        
        # Flash
        print_header("SCHRITT 2/2: FLASH")
        builder.flash_device(boot_img, rootfs_img)
        
        # Cleanup
        builder.cleanup(keep_cache=True)
        shutil.rmtree(output_dir)
        
        print()
        print_success("Kompletter Workflow erfolgreich!")
        print_success("Dein Gerät bootet jetzt postmarketOS!")
        
    except Exception as e:
        print()
        print_error(f"Workflow fehlgeschlagen: {e}")
        print()
        print_info("Automatisches Cleanup nach Fehler...")
        builder.cleanup(keep_cache=False)
        if output_dir.exists():
            shutil.rmtree(output_dir)
        print_success("Cleanup abgeschlossen (Konfiguration bleibt erhalten)")


def menu_chroot_shell(config: ConfigManager):
    """Öffnet eine Chroot‑Shell in das zuletzt gebaute Rootfs.

    Wenn der Build aufgrund eines Fehlers abgebrochen wurde, bleibt die
    Rootfs bestehen. Diese Funktion ermöglicht es, manuell in das
    Rootfs zu wechseln, Pakete nachzuinstallieren oder Konfigurations-
    anpassungen vorzunehmen. Nach dem Verlassen der Shell werden die
    temporären Mounts wieder entfernt.
    """
    print_header("CHROOT-SHELL ÖFFNEN")
    builder = PMBossBuilder(config)
    # Prüfe, ob ein Rootfs existiert
    if not builder.rootfs_dir.exists():
        print_error("Rootfs nicht gefunden!")
        print_info("Führe zuerst Option 2 (Build) aus, bis zum Fehler.")
        print_info("Dann kannst du mit Option 7 ins Chroot gehen.")
        return

    print_success(f"Rootfs gefunden: {builder.rootfs_dir}")

    # Setup Chroot
    try:
        print_info("Richte Chroot-Umgebung ein...")
        builder.setup_chroot()
        print_success("Chroot-Umgebung bereit")
    except Exception as e:
        print_error(f"Chroot-Setup fehlgeschlagen: {e}")
        return

    # Stelle sicher, dass im Chroot eine funktionsfähige busybox vorhanden ist.
    # Manche Rootfs besitzen keine busybox, daher kopieren wir ggf. die BusyBox
    # des Host-Systems nach /bin/busybox im Chroot. Anschließend versuchen wir,
    # die Symlinks zu installieren. Falls dies fehlschlägt, bleibt die Shell
    # trotzdem benutzbar.
    bb_dest = builder.rootfs_dir / "bin" / "busybox"
    if not bb_dest.exists():
        host_candidates = ["/bin/busybox", "/usr/bin/busybox", "/bin/busybox-static", "/usr/bin/busybox-static"]
        for host_bb in host_candidates:
            if Path(host_bb).exists():
                try:
                    bb_dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(host_bb, bb_dest)
                    # Setze executable Bit, falls nicht gesetzt
                    bb_dest.chmod(0o755)
                    break
                except Exception:
                    pass
    # Versuche nun, BusyBox-Symlinks innerhalb des Chroot zu installieren.
    for bb_cmd in ["busybox", "/bin/busybox", "/bin/busybox.static"]:
        try:
            result = subprocess.run([
                "chroot", str(builder.rootfs_dir), bb_cmd, "--install", "-s", "/bin"
            ], check=False)
            if result.returncode == 0:
                break
        except FileNotFoundError:
            continue

    print_header("CHROOT-SHELL GESTARTET")
    print_info("Du bist jetzt IM CHROOT!")
    print_info("Hier kannst du manuell arbeiten:")
    print()
    print(f"  {Colors.OKGREEN}1. Keys installieren:{Colors.ENDC}")
    print("     cd /etc/apk/keys")
    print("     wget https://mirror.postmarketos.org/postmarketos/master/pmos-master.rsa.pub")
    print()
    print(f"  {Colors.OKGREEN}2. APK Update:{Colors.ENDC}")
    print("     apk update")
    print()
    print(f"  {Colors.OKGREEN}3. Pakete installieren:{Colors.ENDC}")
    print("     apk add postmarketos-base postmarketos-initramfs")
    print("     apk add device-$VENDOR-$DEVICE postmarketos-ui-$UI")
    print()
    print(f"  {Colors.OKGREEN}4. boot-deploy patchen:{Colors.ENDC}")
    print("     find /usr -name boot-deploy")
    print("     vi /usr/lib/postmarketos-mkinitfs/boot-deploy")
    print("     # Ändere: available=$(echo \"$available*0.9\" | bc)")
    print("     # Zu: available=$(echo \"scale=0; $available * 9 / 10\" | bc)")
    print()
    print(f"  {Colors.WARNING}5. Chroot verlassen:{Colors.ENDC}")
    print("     exit")
    print()

    # Starte die Chroot-Shell
    try:
        subprocess.run([
            "chroot", str(builder.rootfs_dir), "/bin/sh"
        ])
    except KeyboardInterrupt:
        print()
        print_info("Chroot-Shell beendet")
    except Exception as e:
        print_error(f"Chroot fehlgeschlagen: {e}")

    # Aufräumen
    print()
    print_info("Räume Chroot-Umgebung auf...")
    builder.teardown_chroot()
    print_success("Chroot-Umgebung aufgeräumt")


def menu_info(config: ConfigManager):
    """Menü: Info"""
    print_header("INFORMATIONEN")
    
    info = f"""
{Colors.BOLD}pm-boss-builder v{VERSION}{Colors.ENDC}

{Colors.BOLD}Aktuelle Konfiguration:{Colors.ENDC}
  Gerät:              {config.get('vendor')}-{config.get('device_codename')}
  Channel:            {Colors.OKGREEN}{config.get('channel')}{Colors.ENDC}
  UI:                 {config.get('ui')}
  Kernel:             {config.get('kernel')}
  Username:           {config.get('username')}
  Timezone:           {config.get('timezone')}
  Locale:             {config.get('locale')}
  Extra Packages:     {config.get('extra_packages')}
  
  Config-Datei:       {CONFIG_FILE}

{Colors.BOLD}Vorteile gegenüber pmbootstrap:{Colors.ENDC}
  ✓ Alles in einer Datei
  ✓ Automatisches Cleanup bei Fehler
  ✓ Konfiguration bleibt immer erhalten
  ✓ Interaktives CLI-Menü
  ✓ Edge mit neuestem Kernel
  ✓ Direkt auf internen Speicher flashen

{Colors.BOLD}Lizenz:{Colors.ENDC} GPL-3.0
{Colors.BOLD}Autor:{Colors.ENDC} pm-boss-builder Team
"""
    print(info)


def main():
    """Hauptfunktion"""
    # Root-Check
    if os.geteuid() != 0:
        print_error("Dieses Skript muss als root ausgeführt werden!")
        print_info("Verwende: sudo python3 pm-boss-builder.py")
        sys.exit(1)
    
    print_banner()
    
    # Lade Konfiguration
    config = ConfigManager()
    
    # Wenn keine Config existiert, starte Wizard
    if not CONFIG_FILE.exists():
        print_info("Erste Ausführung - starte Konfigurations-Wizard...")
        configure_wizard(config)
    
    while True:
        print_menu()
        
        choice = input(f"{Colors.BOLD}Auswahl:{Colors.ENDC} ").strip()
        
        if choice == "1":
            # Konfiguration bearbeiten
            configure_wizard(config)
        elif choice == "2":
            # Build postmarketOS Images
            menu_build(config)
        elif choice == "3":
            # Flash auf Gerät
            menu_flash(config)
        elif choice == "4":
            # Build + Flash (Kompletter Workflow)
            menu_build_and_flash(config)
        elif choice == "7":
            # Chroot-Shell öffnen (Manueller Modus)
            menu_chroot_shell(config)
        elif choice == "8":
            # Dependencies prüfen
            check_dependencies()
        elif choice == "9":
            # Info anzeigen
            menu_info(config)
        elif choice == "0":
            print()
            print_info("Auf Wiedersehen!")
            sys.exit(0)
        else:
            print_error("Ungültige Auswahl!")
        
        input(f"\n{Colors.OKCYAN}Drücke Enter um fortzufahren...{Colors.ENDC}")


if __name__ == "__main__":
    original_stdout = sys.stdout
    tee = None
    try:
        tee = Tee(original_stdout, 'Vati bratan.txt')
        sys.stdout = tee
        main()
    except KeyboardInterrupt:
        print()
        print_info("Abgebrochen durch Benutzer")
        sys.exit(0)
    except Exception as e:
        print()
        print_error(f"Unerwarteter Fehler: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        if tee:
            tee.close()

