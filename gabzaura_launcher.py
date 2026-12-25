#!/usr/bin/env python3
"""
Gabzaura - Launcher per Minecraft Java Edition

- Al primo avvio chiede il login Microsoft per collegare l'account Minecraft.
- Barra laterale: Gioca / Skin / Mod e texture (Modrinth) / Installati.
- Skin: libreria di skin PNG; si possono applicare dal launcher oppure
  cambiare in game dal menu della mod Gabzaura (Shift destro).
- Versioni scaricate live da Mojang: le nuove compaiono da sole.
- Loader: Vanilla, Fabric, Forge. Un'istanza separata per versione+loader.
- Ottimizzazione: flag JVM Aikar + mod di performance automatiche (Fabric).

Requisiti:  pip install minecraft-launcher-lib
Avvio:      python gabzaura_launcher.py

CONFIGURAZIONE (una sola volta, la fa lo sviluppatore, non gli utenti):
  registra un'app su portal.azure.com e scrivi il Client ID in MS_CLIENT_ID.
  Redirect URI da registrare (tipo "Mobile e desktop"): http://localhost
"""

import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import tkinter as tk
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import minecraft_launcher_lib as mll
except ImportError:
    print("Installa la dipendenza con:  pip install minecraft-launcher-lib")
    sys.exit(1)

# ------------------------------------------------------------ configurazione
APP_NAME = "Gabzaura"
MS_CLIENT_ID = "97f6198a-0f23-4ae4-8a46-09bb445cef99"          # <-- INSERISCI QUI il Client ID Azure della tua app
MS_REDIRECT = "http://localhost"

ROOT = Path.home() / ".gabzaura"
MC_DIR = ROOT / "minecraft"
INSTANCES_DIR = ROOT / "instances"
CLIENT_MOD_DIR = ROOT / "client_mod"
SKINS_DIR = ROOT / "skins"
SKINS_META = SKINS_DIR / "skins.json"
CONFIG_FILE = ROOT / "config.json"
for d in (ROOT, MC_DIR, INSTANCES_DIR, CLIENT_MOD_DIR, SKINS_DIR):
    d.mkdir(parents=True, exist_ok=True)

API = "https://api.modrinth.com/v2"
SKIN_API = "https://api.minecraftservices.com/minecraft/profile/skins"

PERF_MODS = ["fabric-api", "sodium", "lithium", "ferrite-core",
             "modernfix", "entityculling", "immediatelyfast"]

AIKAR_FLAGS = [
    "-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions", "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch", "-XX:G1NewSizePercent=30", "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M", "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5", "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15", "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5", "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem", "-XX:MaxTenuringThreshold=1",
]

CONTENT_TYPES = {
    "Mod": ("mod", "mods"),
    "Texture (resource pack)": ("resourcepack", "resourcepacks"),
    "Shader": ("shader", "shaderpacks"),
}

BG_SIDE, BG_SIDE_ACTIVE, FG_SIDE = "#1b1b2f", "#3a3a6a", "#e8e8ff"


# ----------------------------------------------------------------- utilita'
def load_config():
    cfg = {"ram_mb": 4096, "show_snapshots": False, "last_version": "",
           "loader": "Vanilla", "optimize": True, "client_id": "",
           "ms_refresh": "", "ms_name": "", "ms_uuid": ""}
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Gabzaura/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, dest: Path):
    req = urllib.request.Request(url, headers={"User-Agent": "Gabzaura/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def open_path(path):
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ------------------------------------------------------------------ Modrinth
def modrinth_search(query, ptype, mc_version, loader):
    facets = [[f"project_type:{ptype}"], [f"versions:{mc_version}"]]
    if ptype == "mod" and loader in ("Fabric", "Forge"):
        facets.append([f"categories:{loader.lower()}"])
    q = urllib.parse.urlencode({
        "query": query, "facets": json.dumps(facets), "limit": 40,
        "index": "relevance" if query else "downloads",
    })
    return http_json(f"{API}/search?{q}")["hits"]


def install_project(project, ptype, mc_version, loader, dest: Path, log, seen=None):
    """Scarica un progetto Modrinth (id o slug) + dipendenze obbligatorie."""
    seen = seen if seen is not None else set()
    if project in seen:
        return
    seen.add(project)
    dest.mkdir(parents=True, exist_ok=True)
    params = {"game_versions": json.dumps([mc_version])}
    if ptype == "mod" and loader in ("Fabric", "Forge"):
        params["loaders"] = json.dumps([loader.lower()])
    versions = http_json(f"{API}/project/{project}/version?{urllib.parse.urlencode(params)}")
    if not versions:
        log(f"  - {project}: nessuna versione compatibile con {mc_version}")
        return
    v = versions[0]
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    target = dest / f["filename"]
    if target.exists() or (dest / (f["filename"] + ".disabled")).exists():
        log(f"  = {f['filename']}: gia' presente")
    else:
        log(f"  + scarico {f['filename']}...")
        download(f["url"], target)
    if ptype == "mod":
        for dep in v.get("dependencies", []):
            if dep.get("dependency_type") == "required" and dep.get("project_id"):
                try:
                    install_project(dep["project_id"], "mod", mc_version, loader, dest, log, seen)
                except Exception as e:
                    log(f"  ! dipendenza {dep['project_id']}: {e}")


def install_perf_mods(mc_version, mods_dir, log):
    seen = set()
    for slug in PERF_MODS:
        try:
            install_project(slug, "mod", mc_version, "Fabric", mods_dir, log, seen)
        except Exception as e:
            log(f"  ! {slug}: errore ({e})")


# ------------------------------------------------------------ login Microsoft
class _Catcher(BaseHTTPRequestHandler):
    result = None

    def do_GET(self):
        if "code=" in self.path or "error=" in self.path:
            _Catcher.result = self.path
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<html><body style='font-family:sans-serif;text-align:center;margin-top:80px'>"
                         "<h2>Gabzaura: login completato</h2>Puoi chiudere questa scheda "
                         "e tornare al launcher.</body></html>".encode("utf-8"))

    def log_message(self, *args):
        pass


def microsoft_login(client_id, timeout=180):
    """Apre il browser, cattura il redirect su localhost e completa il login."""
    srv = HTTPServer(("127.0.0.1", 0), _Catcher)
    redirect = f"http://localhost:{srv.server_address[1]}"
    _Catcher.result = None
    url, state, verifier = mll.microsoft_account.get_secure_login_data(client_id, redirect)
    webbrowser.open(url)
    srv.timeout = 1
    deadline = time.time() + timeout
    try:
        while _Catcher.result is None and time.time() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    if _Catcher.result is None:
        raise RuntimeError("Tempo scaduto: login non completato.")
    code = mll.microsoft_account.parse_auth_code_url(redirect + _Catcher.result, state)
    return mll.microsoft_account.complete_login(client_id, None, redirect, code, verifier)


# ---------------------------------------------------------------------- skin
def load_skin_meta():
    try:
        return json.loads(SKINS_META.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_skin_meta(meta):
    SKINS_META.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Il file non e' un PNG valido.")
    return struct.unpack(">II", head[16:24])


def upload_skin(token, path: Path, slim: bool):
    boundary = "----Gabzaura" + str(time.time_ns())
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"variant\"\r\n\r\n"
        f"{'slim' if slim else 'classic'}\r\n".encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{path.name}\"\r\nContent-Type: image/png\r\n\r\n".encode(),
        path.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    req = urllib.request.Request(SKIN_API, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    })
    try:
        with urllib.request.urlopen(req, timeout=30):
            return
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Errore {e.code} dal server Mojang") from e


# --------------------------------------------------------------------- GUI
class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1000x680")
        self.minsize(900, 620)
        self.cfg = load_config()
        self.versions = []
        self.busy = False
        self.hits = []
        self._skin_img = None
        self.root_frame = None
        self.refresh_versions()
        if self.cfg.get("ms_refresh"):
            self.show_main()
        else:
            self.show_login()

    def _reset_root(self):
        if self.root_frame is not None:
            self.root_frame.destroy()
        self.root_frame = ttk.Frame(self)
        self.root_frame.pack(fill="both", expand=True)

    # -------------------------------------------------------------- login
    def show_login(self):
        self._reset_root()
        box = ttk.Frame(self.root_frame)
        box.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(box, text=APP_NAME, font=("", 32, "bold")).pack(pady=(0, 8))
        ttk.Label(box, text="Benvenuto! Per iniziare collega il tuo account Microsoft\n"
                            "con cui hai acquistato Minecraft Java Edition.",
                  justify="center").pack(pady=8)
        self.var_cid = tk.StringVar(value=self.cfg.get("client_id", ""))
        if not MS_CLIENT_ID:
            ttk.Label(box, text="Azure Client ID (configurazione sviluppatore):",
                      foreground="#a60").pack(pady=(10, 2))
            ttk.Entry(box, textvariable=self.var_cid, width=44).pack()
        self.btn_login = ttk.Button(box, text="Accedi con Microsoft", command=self.do_login)
        self.btn_login.pack(pady=14, ipadx=14, ipady=6)
        self.var_login_msg = tk.StringVar()
        ttk.Label(box, textvariable=self.var_login_msg, wraplength=420,
                  justify="center").pack()

    def do_login(self):
        cid = MS_CLIENT_ID or self.var_cid.get().strip()
        if not cid:
            return messagebox.showinfo(
                APP_NAME, "Manca l'Azure Client ID.\nRegistra l'app su portal.azure.com "
                          "(redirect http://localhost) e scrivilo in MS_CLIENT_ID.")
        self.btn_login.configure(state="disabled")
        self.var_login_msg.set("Si e' aperto il browser: completa l'accesso Microsoft...")

        def work():
            try:
                data = microsoft_login(cid)
                self.cfg.update(client_id=cid, ms_name=data["name"], ms_uuid=data["id"],
                                ms_refresh=data["refresh_token"])
                save_config(self.cfg)
                self.after(0, self.show_main)
            except Exception as e:
                msg = str(e)
                if type(e).__name__ == "AccountNotOwnGame":
                    msg = "Questo account Microsoft non possiede Minecraft Java Edition."
                self.after(0, lambda: (self.var_login_msg.set(f"Login fallito: {msg}"),
                                       self.btn_login.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()

    def logout(self):
        if messagebox.askyesno(APP_NAME, "Disconnettere l'account? Dovrai rifare il login."):
            self.cfg.update(ms_refresh="", ms_name="", ms_uuid="")
            save_config(self.cfg)
            self.show_login()

    # ---------------------------------------------------------- layout main
    def show_main(self):
        self._reset_root()
        side = tk.Frame(self.root_frame, bg=BG_SIDE, width=190)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text=APP_NAME, bg=BG_SIDE, fg="white",
                 font=("", 18, "bold")).pack(pady=(18, 18))

        self.content = ttk.Frame(self.root_frame)
        self.content.pack(side="left", fill="both", expand=True)

        self.pages, self.nav_btns = {}, {}
        for key, label in (("play", "▶  Gioca"), ("skins", "🧍  Skin"),
                           ("store", "⬇  Mod e Texture"), ("files", "📁  Installati")):
            b = tk.Button(side, text=label, anchor="w", bg=BG_SIDE, fg=FG_SIDE,
                          activebackground=BG_SIDE_ACTIVE, activeforeground="white",
                          relief="flat", bd=0, font=("", 12), padx=18, pady=10,
                          command=lambda k=key: self.show_page(k))
            b.pack(fill="x")
            self.nav_btns[key] = b
            self.pages[key] = ttk.Frame(self.content)

        tk.Label(side, text=f"● {self.cfg['ms_name']}", bg=BG_SIDE, fg="#7fe08a",
                 anchor="w", padx=18).pack(side="bottom", fill="x", pady=(0, 14))
        tk.Button(side, text="Disconnetti account", bg=BG_SIDE, fg="#aaaacc", relief="flat",
                  bd=0, activebackground=BG_SIDE_ACTIVE, command=self.logout
                  ).pack(side="bottom", fill="x", padx=10, pady=4)

        self._build_play(self.pages["play"])
        self._build_skins(self.pages["skins"])
        self._build_store(self.pages["store"])
        self._build_files(self.pages["files"])
        self.show_page("play")
        self.refilter()

    def show_page(self, key):
        for k, f in self.pages.items():
            f.pack_forget()
            self.nav_btns[k].configure(bg=BG_SIDE)
        self.pages[key].pack(fill="both", expand=True)
        self.nav_btns[key].configure(bg=BG_SIDE_ACTIVE)
        if key == "files":
            self.refresh_files()
        if key == "skins":
            self.refresh_skins()

    # ------------------------------------------------------------ pagina Gioca
    def _build_play(self, main):
        pad = {"padx": 10, "pady": 5}
        ttk.Label(main, text="Gioca", font=("", 16, "bold")).pack(anchor="w", **pad)

        ver = ttk.LabelFrame(main, text="Versione")
        ver.pack(fill="x", **pad)
        self.var_snap = tk.BooleanVar(value=self.cfg["show_snapshots"])
        ttk.Checkbutton(ver, text="Mostra snapshot / beta / alpha", variable=self.var_snap,
                        command=self.refilter).grid(row=0, column=0, columnspan=3, **pad, sticky="w")
        ttk.Label(ver, text="Versione:").grid(row=1, column=0, **pad, sticky="w")
        self.var_ver = tk.StringVar()
        self.cb_ver = ttk.Combobox(ver, textvariable=self.var_ver, state="readonly", width=24)
        self.cb_ver.grid(row=1, column=1, **pad)
        self.cb_ver.bind("<<ComboboxSelected>>", lambda e: self.refresh_files())
        ttk.Button(ver, text="Aggiorna lista", command=self.refresh_versions).grid(row=1, column=2, **pad)
        ttk.Label(ver, text="Loader:").grid(row=2, column=0, **pad, sticky="w")
        self.var_loader = tk.StringVar(value=self.cfg["loader"])
        cb = ttk.Combobox(ver, textvariable=self.var_loader, state="readonly", width=24,
                          values=["Vanilla", "Fabric", "Forge"])
        cb.grid(row=2, column=1, **pad)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_files())

        perf = ttk.LabelFrame(main, text="Prestazioni")
        perf.pack(fill="x", **pad)
        ttk.Label(perf, text="RAM (MB):").grid(row=0, column=0, **pad, sticky="w")
        self.var_ram = tk.IntVar(value=self.cfg["ram_mb"])
        ttk.Scale(perf, from_=1024, to=16384, variable=self.var_ram, length=300,
                  command=lambda v: self.var_ram.set(int(float(v)) // 256 * 256)
                  ).grid(row=0, column=1, **pad)
        ttk.Label(perf, textvariable=self.var_ram, width=6).grid(row=0, column=2, **pad)
        self.var_opt = tk.BooleanVar(value=self.cfg["optimize"])
        ttk.Checkbutton(perf, text="Ottimizzazione automatica (flag JVM + mod FPS con Fabric)",
                        variable=self.var_opt).grid(row=1, column=0, columnspan=3, **pad, sticky="w")

        self.progress = ttk.Progressbar(main, mode="determinate")
        self.progress.pack(fill="x", **pad)
        self.log_box = tk.Text(main, height=8, state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True, **pad)
        self.btn_play = ttk.Button(main, text="GIOCA", command=self.on_play)
        self.btn_play.pack(fill="x", **pad, ipady=6)

    def log(self, msg):
        def _do():
            try:
                self.log_box.configure(state="normal")
                self.log_box.insert("end", msg + "\n")
                self.log_box.see("end")
                self.log_box.configure(state="disabled")
            except (tk.TclError, AttributeError):
                pass
        self.after(0, _do)

    # ------------------------------------------------------------ pagina Skin
    def _build_skins(self, f):
        pad = {"padx": 10, "pady": 5}
        ttk.Label(f, text="Le tue skin", font=("", 16, "bold")).pack(anchor="w", **pad)
        ttk.Label(f, wraplength=680, justify="left",
                  text="Aggiungi qui le tue skin (PNG 64x64). Puoi applicarle subito all'account "
                       "da qui, oppure cambiarle in game: apri il menu con Shift destro → Skin.").pack(
            anchor="w", **pad)
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True, **pad)

        side = ttk.Frame(body)
        side.pack(side="right", fill="y", padx=(10, 0))
        self.skin_preview = tk.Label(side, text="Anteprima", bg="#222", fg="#888",
                                     width=20, height=9)
        self.skin_preview.pack(pady=(0, 8))
        for text, cmd in (("Aggiungi skin...", self.skin_add),
                          ("Applica al mio account", self.skin_apply),
                          ("Cambia modello (classic/slim)", self.skin_toggle_model),
                          ("Rimuovi", self.skin_remove),
                          ("Apri cartella skin", lambda: open_path(SKINS_DIR))):
            ttk.Button(side, text=text, command=cmd).pack(fill="x", pady=2)
        self.var_skin_msg = tk.StringVar()
        ttk.Label(side, textvariable=self.var_skin_msg, wraplength=190,
                  foreground="#2a7").pack(pady=6)

        self.stree = ttk.Treeview(body, columns=("name", "model"), show="headings",
                                  selectmode="browse")
        self.stree.heading("name", text="Skin")
        self.stree.heading("model", text="Modello")
        self.stree.column("name", width=300)
        self.stree.column("model", width=120)
        self.stree.pack(side="left", fill="both", expand=True)
        self.stree.bind("<<TreeviewSelect>>", lambda e: self.skin_show_preview())

    def refresh_skins(self):
        self.stree.delete(*self.stree.get_children())
        meta = load_skin_meta()
        for p in sorted(SKINS_DIR.glob("*.png"), key=lambda x: x.name.lower()):
            self.stree.insert("", "end", iid=p.name,
                              values=(p.name, "slim (Alex)" if meta.get(p.name) == "slim"
                                      else "classic (Steve)"))

    def _skin_selected(self):
        sel = self.stree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Seleziona prima una skin dalla lista.")
            return None
        return sel[0]

    def skin_add(self):
        files = filedialog.askopenfilenames(title="Scegli le skin", filetypes=[("PNG", "*.png")])
        meta = load_skin_meta()
        for f in files:
            src = Path(f)
            try:
                w, h = png_size(src)
                if (w, h) not in ((64, 64), (64, 32)):
                    raise ValueError(f"Dimensione {w}x{h} non valida (serve 64x64).")
            except Exception as e:
                messagebox.showerror(APP_NAME, f"{src.name}: {e}")
                continue
            dest, n = SKINS_DIR / src.name, 1
            while dest.exists():
                dest = SKINS_DIR / f"{src.stem}_{n}.png"
                n += 1
            shutil.copy(src, dest)
            slim = messagebox.askyesno(
                APP_NAME, f"'{dest.name}' ha le braccia sottili (modello slim / Alex)?\n"
                          "Rispondi No se e' il modello classico (Steve).")
            meta[dest.name] = "slim" if slim else "classic"
        save_skin_meta(meta)
        self.refresh_skins()

    def skin_remove(self):
        name = self._skin_selected()
        if name and messagebox.askyesno(APP_NAME, f"Rimuovere {name}?"):
            (SKINS_DIR / name).unlink(missing_ok=True)
            meta = load_skin_meta()
            meta.pop(name, None)
            save_skin_meta(meta)
            self.refresh_skins()

    def skin_toggle_model(self):
        name = self._skin_selected()
        if name:
            meta = load_skin_meta()
            meta[name] = "classic" if meta.get(name) == "slim" else "slim"
            save_skin_meta(meta)
            self.refresh_skins()
            self.stree.selection_set(name)

    def skin_show_preview(self):
        sel = self.stree.selection()
        if not sel:
            return
        try:
            src = tk.PhotoImage(file=str(SKINS_DIR / sel[0]))
            img = tk.PhotoImage()
            # testa (8,8)-(16,16) ingrandita 12x
            img.tk.call(img, "copy", src, "-from", 8, 8, 16, 16, "-zoom", 12, 12)
            self._skin_img = img
            self.skin_preview.configure(image=img, text="", width=96 * 1 + 0, height=96)
        except Exception:
            self._skin_img = None
            self.skin_preview.configure(image="", text="Anteprima\nnon disponibile",
                                        width=20, height=9)

    def skin_apply(self):
        name = self._skin_selected()
        if not name:
            return
        slim = load_skin_meta().get(name) == "slim"
        self.var_skin_msg.set("Caricamento in corso...")

        def work():
            try:
                data = self.refresh_session()
                upload_skin(data["access_token"], SKINS_DIR / name, slim)
                self.after(0, lambda: self.var_skin_msg.set(
                    "Skin applicata! Rientra in gioco per vederla."))
            except Exception as e:
                self.after(0, lambda: self.var_skin_msg.set(f"Errore: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def refresh_session(self):
        data = mll.microsoft_account.complete_refresh(
            self.cfg["client_id"], None, MS_REDIRECT, self.cfg["ms_refresh"])
        self.cfg["ms_refresh"] = data["refresh_token"]
        save_config(self.cfg)
        return data

    # ------------------------------------------------------ pagina Modrinth
    def _build_store(self, f):
        pad = {"padx": 10, "pady": 4}
        ttk.Label(f, text="Mod, texture e shader (Modrinth)", font=("", 16, "bold")).pack(anchor="w", **pad)
        top = ttk.Frame(f)
        top.pack(fill="x", **pad)
        self.var_ctype = tk.StringVar(value="Mod")
        ttk.Combobox(top, textvariable=self.var_ctype, state="readonly", width=24,
                     values=list(CONTENT_TYPES)).pack(side="left", padx=4)
        self.var_query = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.var_query, width=36)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self.do_search())
        ttk.Button(top, text="Cerca", command=self.do_search).pack(side="left", padx=4)
        self.var_store_info = tk.StringVar(value="Cerca per la versione/loader scelti nella pagina Gioca.")
        ttk.Label(f, textvariable=self.var_store_info).pack(anchor="w", **pad)

        self.tree = ttk.Treeview(f, columns=("title", "author", "downloads", "desc"),
                                 show="headings", selectmode="extended")
        for c, t, w in (("title", "Nome", 170), ("author", "Autore", 100),
                        ("downloads", "Download", 80), ("desc", "Descrizione", 320)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True, **pad)
        bar = ttk.Frame(f)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="Installa selezionati", command=self.install_selected).pack(side="left", padx=4)
        ttk.Button(bar, text="Apri pagina su Modrinth", command=self.open_modrinth_page).pack(side="left", padx=4)
        self.store_log = tk.Text(f, height=6, state="disabled", wrap="word")
        self.store_log.pack(fill="x", **pad)

    def store_say(self, msg):
        def _do():
            try:
                self.store_log.configure(state="normal")
                self.store_log.insert("end", msg + "\n")
                self.store_log.see("end")
                self.store_log.configure(state="disabled")
            except tk.TclError:
                pass
        self.after(0, _do)

    def _need_version(self):
        if not self.var_ver.get():
            messagebox.showwarning(APP_NAME, "Seleziona prima una versione nella pagina Gioca.")
            return False
        return True

    def do_search(self):
        if not self._need_version():
            return
        ptype = CONTENT_TYPES[self.var_ctype.get()][0]
        q, ver, loader = self.var_query.get().strip(), self.var_ver.get(), self.var_loader.get()
        self.var_store_info.set("Ricerca in corso...")

        def work():
            try:
                hits = modrinth_search(q, ptype, ver, loader)
            except Exception as e:
                self.after(0, lambda: self.var_store_info.set(f"Errore di rete: {e}"))
                return
            self.after(0, lambda: self._show_hits(hits, ver, loader))
        threading.Thread(target=work, daemon=True).start()

    def _show_hits(self, hits, ver, loader):
        self.hits = hits
        self.tree.delete(*self.tree.get_children())
        for i, h in enumerate(hits):
            self.tree.insert("", "end", iid=str(i), values=(
                h["title"], h.get("author", ""), f"{h.get('downloads', 0):,}",
                h.get("description", "")))
        self.var_store_info.set(f"{len(hits)} risultati per {ver} ({loader}).")

    def install_selected(self):
        sel = [self.hits[int(i)] for i in self.tree.selection()]
        if not sel:
            return messagebox.showinfo(APP_NAME, "Seleziona almeno un elemento.")
        ptype, sub = CONTENT_TYPES[self.var_ctype.get()]
        ver, loader = self.var_ver.get(), self.var_loader.get()
        if ptype == "mod" and loader == "Vanilla":
            return messagebox.showinfo(APP_NAME, "Per le mod scegli Fabric o Forge come loader.")
        dest = self.instance_dir() / sub

        def work():
            seen = set()
            for h in sel:
                self.store_say(f"{h['title']}:")
                try:
                    install_project(h["project_id"], ptype, ver, loader, dest, self.store_say, seen)
                except Exception as e:
                    self.store_say(f"  ! errore: {e}")
            self.store_say("Fatto.")
        threading.Thread(target=work, daemon=True).start()

    def open_modrinth_page(self):
        sel = self.tree.selection()
        if sel:
            h = self.hits[int(sel[0])]
            webbrowser.open(f"https://modrinth.com/{CONTENT_TYPES[self.var_ctype.get()][0]}/{h['slug']}")

    # ----------------------------------------------------- pagina Installati
    def _build_files(self, f):
        pad = {"padx": 10, "pady": 4}
        ttk.Label(f, text="Mod / texture installate", font=("", 16, "bold")).pack(anchor="w", **pad)
        top = ttk.Frame(f)
        top.pack(fill="x", **pad)
        self.var_ftype = tk.StringVar(value="Mod")
        cb = ttk.Combobox(top, textvariable=self.var_ftype, state="readonly", width=24,
                          values=list(CONTENT_TYPES))
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_files())
        ttk.Button(top, text="Aggiorna", command=self.refresh_files).pack(side="left", padx=4)
        ttk.Button(top, text="Apri cartella", command=self.open_folder).pack(side="left", padx=4)
        ttk.Button(top, text="Aggiungi file...", command=self.add_files).pack(side="left", padx=4)

        self.ftree = ttk.Treeview(f, columns=("name", "state"), show="headings", selectmode="extended")
        self.ftree.heading("name", text="File")
        self.ftree.heading("state", text="Stato")
        self.ftree.column("name", width=520)
        self.ftree.column("state", width=110)
        self.ftree.pack(fill="both", expand=True, **pad)
        bar = ttk.Frame(f)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="Attiva / Disattiva", command=self.toggle_files).pack(side="left", padx=4)
        ttk.Button(bar, text="Elimina", command=self.delete_files).pack(side="left", padx=4)

    def _files_dir(self):
        return self.instance_dir() / CONTENT_TYPES[self.var_ftype.get()][1]

    def refresh_files(self):
        if not hasattr(self, "ftree") or not self.var_ver.get():
            return
        self.ftree.delete(*self.ftree.get_children())
        d = self._files_dir()
        for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file():
                off = p.name.endswith(".disabled")
                self.ftree.insert("", "end", iid=p.name, values=(
                    p.name.removesuffix(".disabled"), "DISATTIVATA" if off else "attiva"))

    def toggle_files(self):
        d = self._files_dir()
        for name in self.ftree.selection():
            p = d / name
            p.rename(d / name.removesuffix(".disabled")) if name.endswith(".disabled") \
                else p.rename(d / (name + ".disabled"))
        self.refresh_files()

    def delete_files(self):
        sel = self.ftree.selection()
        if sel and messagebox.askyesno(APP_NAME, f"Eliminare {len(sel)} file?"):
            for name in sel:
                (self._files_dir() / name).unlink(missing_ok=True)
            self.refresh_files()

    def add_files(self):
        if not self._need_version():
            return
        for f in filedialog.askopenfilenames(filetypes=[("Mod / pack", "*.jar *.zip"), ("Tutti", "*.*")]):
            shutil.copy(f, self._files_dir())
        self.refresh_files()

    def open_folder(self):
        if self._need_version():
            open_path(self._files_dir())

    # ----------------------------------------------------------- versioni
    def refresh_versions(self):
        def work():
            try:
                self.versions = mll.utils.get_version_list()
                self.log(f"Trovate {len(self.versions)} versioni (aggiornate da Mojang).")
            except Exception as e:
                self.log(f"Impossibile scaricare la lista versioni: {e}")
                try:
                    self.versions = mll.utils.get_installed_versions(str(MC_DIR))
                except Exception:
                    self.versions = []
            self.after(0, self.refilter)
        threading.Thread(target=work, daemon=True).start()

    def refilter(self):
        if not hasattr(self, "cb_ver"):
            return
        try:
            show_all = self.var_snap.get()
            ids = [v["id"] for v in self.versions if show_all or v["type"] == "release"]
            self.cb_ver["values"] = ids
            if self.cfg["last_version"] in ids and not self.var_ver.get():
                self.var_ver.set(self.cfg["last_version"])
            elif ids and self.var_ver.get() not in ids:
                self.var_ver.set(ids[0])
            self.refresh_files()
        except tk.TclError:
            pass

    def instance_dir(self):
        d = INSTANCES_DIR / f"{self.var_ver.get()}-{self.var_loader.get().lower()}"
        for _, sub in CONTENT_TYPES.values():
            (d / sub).mkdir(parents=True, exist_ok=True)
        return d

    # -------------------------------------------------------------- gioco
    def on_play(self):
        if self.busy:
            return
        if not self.var_ver.get():
            return messagebox.showwarning(APP_NAME, "Seleziona una versione.")
        self.cfg.update(ram_mb=self.var_ram.get(), show_snapshots=self.var_snap.get(),
                        last_version=self.var_ver.get(), loader=self.var_loader.get(),
                        optimize=self.var_opt.get())
        save_config(self.cfg)
        self.busy = True
        self.btn_play.configure(state="disabled")
        threading.Thread(target=self.launch, daemon=True).start()

    def launch(self):
        try:
            mc_ver, loader = self.var_ver.get(), self.var_loader.get()
            game_dir = self.instance_dir()
            progress = {"max": 1}
            cb = {
                "setStatus": lambda s: self.log(s),
                "setMax": lambda m: progress.update(max=max(m, 1)),
                "setProgress": lambda p: self.after(
                    0, lambda: self.progress.configure(value=p * 100 / progress["max"])),
            }

            self.log("Verifico l'account Microsoft...")
            try:
                session = self.refresh_session()
            except Exception:
                self.after(0, lambda: (
                    messagebox.showwarning(APP_NAME, "La sessione e' scaduta: rifai il login."),
                    self.cfg.update(ms_refresh=""), save_config(self.cfg), self.show_login()))
                return

            self.log(f"Installo Minecraft {mc_ver}...")
            mll.install.install_minecraft_version(mc_ver, str(MC_DIR), callback=cb)
            launch_id = mc_ver

            if loader == "Fabric":
                if not mll.fabric.is_minecraft_version_supported(mc_ver):
                    raise RuntimeError(f"Fabric non supporta {mc_ver}.")
                self.log("Installo Fabric...")
                mll.fabric.install_fabric(mc_ver, str(MC_DIR), callback=cb)
                launch_id = f"fabric-loader-{mll.fabric.get_latest_loader_version()}-{mc_ver}"
            elif loader == "Forge":
                fv = mll.forge.find_forge_version(mc_ver)
                if not fv:
                    raise RuntimeError(f"Nessuna versione Forge trovata per {mc_ver}.")
                self.log(f"Installo Forge {fv}...")
                mll.forge.install_forge_version(fv, str(MC_DIR), callback=cb)
                launch_id = mll.forge.forge_to_installed_version(fv)

            jvm_args = [f"-Xmx{self.cfg['ram_mb']}M", f"-Xms{min(self.cfg['ram_mb'], 2048)}M",
                        f"-Dgabzaura.skins={SKINS_DIR}"]   # la mod in game legge le skin da qui
            if self.cfg["optimize"]:
                jvm_args += AIKAR_FLAGS
                if loader == "Fabric":
                    self.log("Controllo i mod di performance...")
                    install_perf_mods(mc_ver, game_dir / "mods", self.log)

            if loader == "Fabric":
                for jar in CLIENT_MOD_DIR.glob(f"gabzaura-{mc_ver}*.jar"):
                    shutil.copy(jar, game_dir / "mods" / jar.name)
                    self.log(f"Mod Gabzaura (menu in game) installata: {jar.name}")

            options = {
                "username": session["name"],
                "uuid": session["id"],
                "token": session["access_token"],
                "jvmArguments": jvm_args,
                "gameDirectory": str(game_dir),
            }
            cmd = mll.command.get_minecraft_command(launch_id, str(MC_DIR), options)
            self.log(f"Avvio il gioco come {session['name']}!")
            self.after(0, lambda: self.progress.configure(value=100))
            proc = subprocess.Popen(cmd, cwd=str(game_dir))
            proc.wait()
            self.log(f"Gioco chiuso (codice {proc.returncode}).")
        except Exception as e:
            self.log(f"ERRORE: {e}")
            self.after(0, lambda: messagebox.showerror(APP_NAME, str(e)))
        finally:
            self.busy = False
            self.after(0, lambda: self.btn_play.configure(state="normal"))


if __name__ == "__main__":
    Launcher().mainloop()
