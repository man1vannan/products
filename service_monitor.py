import socket
import requests
import subprocess
import tkinter as tk
from datetime import datetime
import threading
import time
import json
import os

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False


# ---------------- CONFIG ----------------
BUNDLE_BASE = r"C:\Projects\nskv22devbundle"
CONFIG_FILE = os.path.join(BUNDLE_BASE, "service_monitor_config.json")

PHP_BASES = {
    9000: r"php-8.3.22-nts-Win32-vs16-x64",
    9002: r"php-7.4.25-Win32-vc15-x64",
    9004: r"php-8.4.16-nts-Win32-vs17-x64",
}

SLOW_HTTP = 1.5   # seconds
SLOW_TCP  = 0.8   # seconds

# ---------------- HELPER FUNCTIONS ----------------

def kill_port(port):
    """Kill any process using the specified port"""
    try:
        result = subprocess.run(
            f'netstat -ano | findstr :{port}',
            shell=True, capture_output=True, text=True
        )
        for line in result.stdout.strip().split('\n'):
            if f':{port}' in line and 'LISTENING' in line:
                parts = line.split()
                pid = parts[-1]
                subprocess.run(f'taskkill /F /PID {pid}', shell=True, 
                             capture_output=True)
    except Exception:
        pass

def start_php(port):
    """Start PHP-CGI on specified port in a new console window"""
    php_dir = PHP_BASES.get(port)
    if not php_dir:
        return False
    
    full_path = rf"{BUNDLE_BASE}\{php_dir}"
    php_exe = rf"{full_path}\php-cgi.exe"
    
    kill_port(port)
    time.sleep(0.5)
    
    subprocess.Popen(
        [php_exe, '-b', f'127.0.0.1:{port}'],
        cwd=full_path,
        creationflags=subprocess.CREATE_NEW_CONSOLE
    )
    return True

# ---------------- RESTART COMMANDS ----------------

def php_restart_cmd(port):
    # Return port number - actual restart handled by start_php()
    return ("php", port)

def angular_restart_cmd(port, path, serve_path):
    return (
        f'for /f "tokens=5" %%a in (\'netstat -ano ^| findstr :{port}\') '
        f'do taskkill /F /PID %%a >nul 2>&1 & '
        f'start cmd.exe /k "cd {path} && '
        f'ng serve --disable-host-check --serve-path={serve_path}"'
    )


# ---------------- SERVICES ----------------

SERVICES = [
    {
        "name": "Nginx",
        "type": "tcp",
        "host": "127.0.0.1",
        "port": 9098,
        "restart": "nginx -s reload"
    },
    {
        "name": "PHP 9000",
        "type": "tcp",
        "host": "127.0.0.1",
        "port": 9000,
        "restart": php_restart_cmd(9000)
    },
    {
        "name": "PHP 9002",
        "type": "tcp",
        "host": "127.0.0.1",
        "port": 9002,
        "restart": php_restart_cmd(9002)
    },
    {
        "name": "PHP 9004",
        "type": "tcp",
        "host": "127.0.0.1",
        "port": 9004,
        "restart": php_restart_cmd(9004)
    },
    {
        "name": "Redis",
        "type": "tcp",
        "host": "127.0.0.1",
        "port": 6379,
        "restart": "redis-server --service-start"
    },
    {
        "name": "Angular v22",
        "type": "http",
        "url": "http://localhost:4200/v22/",
        "restart": angular_restart_cmd(
            4200, r"C:\Projects\qc-nskapp-local", "/v22/"
        )
    },
    {
        "name": "Angular v25",
        "type": "http",
        "url": "http://localhost:4600/v25/",
        "restart": angular_restart_cmd(
            4600, r"C:\Projects\qc-nskapp-v25", "/v25/"
        )
    },
]

# ---------------- CHECKERS ----------------

def check_tcp(host, port, timeout=1):
    start = datetime.now()
    try:
        socket.create_connection((host, port), timeout).close()
        elapsed = (datetime.now() - start).total_seconds()
        return True, elapsed
    except (socket.error, socket.timeout, OSError):
        return False, None

def check_http(url, timeout=3):
    start = datetime.now()
    try:
        r = requests.get(url, timeout=timeout)
        elapsed = (datetime.now() - start).total_seconds()
        return r.status_code < 500, elapsed
    except (requests.RequestException, ConnectionError):
        return False, None

def get_process_by_port(port):
    """Get process info (PID, CPU%, RAM MB) for a port"""
    if not HAS_PSUTIL:
        return None, None, None
    
    try:
        for conn in psutil.net_connections(kind='inet'):
            if conn.laddr.port == port and conn.status == 'LISTEN':
                pid = conn.pid
                if pid:
                    proc = psutil.Process(pid)
                    cpu = proc.cpu_percent(interval=1)
                    mem = proc.memory_info().rss / (1024 * 1024)  # MB
                    return pid, cpu, mem
    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
        pass
    return None, None, None

def get_process_by_name(name_pattern):
    """Get process info by name pattern"""
    if not HAS_PSUTIL:
        return None, None, None
    
    try:
        for proc in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_info']):
            if name_pattern.lower() in proc.info['name'].lower():
                cpu = proc.cpu_percent(interval=1)
                mem = proc.memory_info().rss / (1024 * 1024)  # MB
                return proc.info['pid'], cpu, mem
    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
        pass
    return None, None, None

# ---------------- UI ----------------

class DevWidget:
    
    def run_restart(self, command, name, host="127.0.0.1", port=None):
        if not command:
            self.log(f"{name}: no restart command")
            return

        def worker():
            self.log(f"{name}: restarting...")

            try:
                # Handle PHP restart specially
                if isinstance(command, tuple) and command[0] == "php":
                    php_port = command[1]
                    start_php(php_port)
                else:
                    subprocess.Popen(command, shell=True)
            except Exception as e:
                self.log(f"{name}: restart failed - {e}")
                return

            # wait max 15 seconds for port to open
            if port:
                for i in range(15):
                    time.sleep(1)
                    up, _ = check_tcp(host, port)
                    if up:
                        self.log(f"{name}: started successfully")
                        # force UI update immediately
                        self.root.after(0, lambda: self.set_service_up(name))
                        return

                self.log(f"{name}: restart timeout (port not open)")
            else:
                self.log(f"{name}: restart command sent")

        threading.Thread(target=worker, daemon=True).start()



    def __init__(self, root):
        self.root = root
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#1e1e1e")
        
        # State flags
        self.services_visible = False
        self.console_visible = False
        self.service_status = {}  # Track status for each service

        # Header with overall status
        self.header_frame = tk.Frame(root, bg="#333")
        self.header_frame.pack(fill="x")
        
        # Bind drag to header frame
        self.header_frame.bind("<Button-1>", self.start_move)
        self.header_frame.bind("<B1-Motion>", self.on_move)
        
        # Overall status dot
        self.overall_dot = tk.Label(
            self.header_frame, text="●", font=("Segoe UI", 14),
            fg="gray", bg="#333"
        )
        self.overall_dot.pack(side="left", padx=(8, 4))
        
        header_label = tk.Label(
            self.header_frame, text="DEV STATUS",
            fg="#fff", bg="#333",
            font=("Segoe UI", 10, "bold")
        )
        header_label.pack(side="left")
        
        # Close button
        close_btn = tk.Label(
            self.header_frame, text="✕",
            fg="#aaa", bg="#333", cursor="hand2",
            font=("Segoe UI", 10)
        )
        close_btn.pack(side="right", padx=8)
        close_btn.bind("<Button-1>", lambda e: self.on_close())
        
        # Expand/collapse services button
        self.services_toggle = tk.Label(
            self.header_frame, text="▶",
            fg="#aaa", bg="#333", cursor="hand2",
            font=("Segoe UI", 10)
        )
        self.services_toggle.pack(side="right", padx=4)
        self.services_toggle.bind("<Button-1>", self.toggle_services)
        
        # Self CPU/RAM usage label (after right-side elements to not push them off)
        self.self_usage_label = tk.Label(
            self.header_frame, text="",
            fg="#888", bg="#333",
            font=("Consolas", 7)
        )
        self.self_usage_label.pack(side="right", padx=(0, 4))

        # Services container (hidden by default)
        self.container = tk.Frame(root, bg="#1e1e1e")
        self.rows = {}
        self.usage_labels = {}

        for s in SERVICES:
            row = tk.Frame(self.container, bg="#1e1e1e")
            row.pack(fill="x", pady=3)

            dot = tk.Label(row, text="●", font=("Segoe UI", 14),
                           fg="gray", bg="#1e1e1e")
            dot.pack(side="left")

            name = tk.Label(row, text=s["name"],
                            fg="#ddd", bg="#1e1e1e",
                            width=10, anchor="w")
            name.pack(side="left", padx=6)
            
            # CPU/RAM usage label
            usage = tk.Label(row, text="",
                            fg="#666", bg="#1e1e1e",
                            font=("Consolas", 7),
                            width=12, anchor="w")
            usage.pack(side="left", padx=2)

            if "restart" in s:
                btn = tk.Button(
                    row,
                    text="↻",
                    width=2,
                    bg="#333",
                    fg="#fff",
                    command=lambda s=s: self.run_restart(
                        s.get("restart"),
                        s["name"],
                        s.get("host"),
                        s.get("port")
                    )
                )
                btn.pack(side="right")

            self.rows[s["name"]] = dot
            self.usage_labels[s["name"]] = usage

        # Console frame (inside container, hidden by default)
        self.console_frame = tk.Frame(self.container, bg="#1e1e1e")
        
        self.console_toggle = tk.Label(
            self.console_frame,
            text="▶ Console",
            fg="#888", bg="#1e1e1e",
            font=("Segoe UI", 8),
            cursor="hand2"
        )
        self.console_toggle.pack(fill="x")
        self.console_toggle.bind("<Button-1>", self.toggle_console)

        # Console text widget (hidden by default)
        self.console = tk.Text(
            self.console_frame,
            height=6,
            bg="#111",
            fg="#9cdcfe",
            font=("Consolas", 8),
            relief="flat"
        )
        self.console.insert("end", "== Dev Widget Console ==\n")

        # Load saved position and set initial size
        config = self.load_config()
        self.root.geometry(f"220x35+{config['x']}+{config['y']}")
        self.root.update_idletasks()
        
        # Save position when window is closed
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        self.update_status()


    

    def update_status(self):
        up_count = 0
        total_count = len(SERVICES)
        
        for s in SERVICES:
            if s["type"] == "tcp":
                up, t = check_tcp(s["host"], s["port"])
                slow = t is not None and t > SLOW_TCP
                # Get CPU/RAM for TCP services by port
                port = s.get("port")
                if port and up:
                    _, cpu, mem = get_process_by_port(port)
                else:
                    cpu, mem = None, None
            else:
                up, t = check_http(s["url"])
                slow = t is not None and t > SLOW_HTTP
                # For HTTP services, try to get by port from URL or name
                cpu, mem = None, None
                if up:
                    if "angular" in s["name"].lower():
                        _, cpu, mem = get_process_by_name("node")
                    elif "node" in s["name"].lower():
                        _, cpu, mem = get_process_by_name("node")

            if up and slow:
                color = "#f39c12"  # orange
            elif up:
                color = "#2ecc71"  # green
                up_count += 1
            else:
                color = "#e74c3c"  # red

            self.rows[s["name"]].config(fg=color)
            self.service_status[s["name"]] = up
            
            # Update CPU/RAM display
            if cpu is not None and mem is not None:
                usage_text = f"{cpu:4.1f}% {mem:5.1f}M"
                self.usage_labels[s["name"]].config(text=usage_text, fg="#888")
            elif up:
                self.usage_labels[s["name"]].config(text="--", fg="#555")
            else:
                self.usage_labels[s["name"]].config(text="", fg="#555")
        
        # Update overall status dot
        if up_count == total_count:
            self.overall_dot.config(fg="#2ecc71")  # green - all running
        elif up_count == 0:
            self.overall_dot.config(fg="#e74c3c")  # red - none running
        else:
            self.overall_dot.config(fg="#f39c12")  # yellow - partial
        
        # Update self CPU/RAM usage
        if HAS_PSUTIL:
            try:
                proc = psutil.Process()
                cpu = proc.cpu_percent(interval=0)
                mem = proc.memory_info().rss / (1024 * 1024)
                self.self_usage_label.config(text=f"[{cpu:.0f}% {mem:.1f}M]")
            except Exception:
                pass

        self.root.after(5000, self.update_status)
        self.last_check = datetime.now()

    def start_move(self, event):
        self.x = event.x
        self.y = event.y

    def on_move(self, event):
        self.root.geometry(f"+{event.x_root - self.x}+{event.y_root - self.y}")
    
    def load_config(self):
        """Load saved position from config file"""
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, 'r') as f:
                    return json.load(f)
        except Exception:
            pass
        return {'x': 60, 'y': 60}
    
    def save_config(self):
        """Save current position to config file"""
        try:
            config = {
                'x': self.root.winfo_x(),
                'y': self.root.winfo_y()
            }
            with open(CONFIG_FILE, 'w') as f:
                json.dump(config, f)
        except Exception:
            pass
    
    def update_window_size(self):
        """Adjust window size based on visible content"""
        self.root.update_idletasks()
        
        # Get current position before resize
        x = self.root.winfo_x()
        y = self.root.winfo_y()
        
        # Fixed width - increased to accommodate CPU/RAM column
        width = 290
        
        # Calculate height dynamically
        if not self.services_visible:
            height = 35  # Just header
        else:
            # Header + services + console toggle + padding
            height = 35 + (len(SERVICES) * 32) + 40
            
            if self.console_visible:
                height += 120  # Console text area height
        
        self.root.geometry(f"{width}x{height}+{x}+{y}")
    
    def toggle_services(self, event=None):
        if self.services_visible:
            self.container.pack_forget()
            self.services_toggle.config(text="▶")
            self.services_visible = False
        else:
            self.container.pack(fill="both", expand=True, padx=8, pady=6)
            self.console_frame.pack(fill="x", pady=(6, 0))
            self.services_toggle.config(text="▼")
            self.services_visible = True
        self.update_window_size()
        
    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self.console.insert("end", f"[{ts}] {msg}\n")
        self.console.see("end")
        
    def toggle_console(self, event=None):
        if self.console_visible:
            self.console.pack_forget()
            self.console_toggle.config(text="▶ Console")
            self.console_visible = False
        else:
            self.console.pack(fill="x", pady=(4, 0))
            self.console_toggle.config(text="▼ Console")
            self.console_visible = True
        self.update_window_size()
            
    def set_service_up(self, name):
        dot = self.rows.get(name)
        if dot:
            dot.config(fg="#2ecc71")
    
    def on_close(self):
        """Save position and close"""
        self.save_config()
        self.root.destroy()


# ---------------- MAIN ----------------

if __name__ == "__main__":
    root = tk.Tk()
    DevWidget(root)
    root.mainloop()
