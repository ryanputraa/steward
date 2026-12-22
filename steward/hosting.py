"""Hosting from home: how friends reach the server, and how the panel gets a real certificate.

    steward hosting status              addresses, port forward, dynamic DNS, certificate, warnings
    steward hosting open                ask the router (UPnP) to forward the game port to this computer
    steward hosting close               remove Steward's port forwards
    steward hosting ddns                update the dynamic DNS name now
    steward hosting ddns token PROVIDER save the token or password for duckdns, cloudflare or namecheap (asked for)
    steward hosting cert [--accept-terms] [--force]    get or renew the panel's Let's Encrypt certificate
    steward hosting firewall            the commands that let the game port through this computer's firewall

UPnP is spoken directly (SSDP discovery, then SOAP to the router's WANIPConnection or WANPPPConnection service);
there's nothing to install. Tokens live in Steward/secrets/. lego (the ACME client) is downloaded on first use
into Steward/runtime/lego and checked against a pinned checksum. Opening the server to the internet is refused
while online-mode is off without a white-list, because then anyone can join as anyone.

The background process calls tick() every few minutes: it keeps the port forward and the DNS name current and
renews the certificate when fewer than 30 days are left.
"""
import datetime
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from steward import config, props
from steward.install import keys, net, util
from steward.install.net import UserError
from steward import fsutil

WIN = sys.platform.startswith("win")
SSDP = ("239.255.255.250", 1900)
SEARCH_TARGETS = ("urn:schemas-upnp-org:device:InternetGatewayDevice:1",
                  "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
                  "urn:schemas-upnp-org:service:WANIPConnection:1",
                  "urn:schemas-upnp-org:service:WANPPPConnection:1")
WAN_SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1",
                "urn:schemas-upnp-org:service:WANPPPConnection:1")
DESCRIPTION = "Steward Minecraft"
LEASE_S = 7 * 24 * 3600          # used when a router refuses permanent forwards
PUBLIC_IP_URLS = ("https://api.ipify.org", "https://ipv4.icanhazip.com")
DDNS_PROVIDERS = ("duckdns", "cloudflare", "namecheap")
CLOUDFLARE = "https://api.cloudflare.com/client/v4"
TWO_LEVEL_SUFFIXES = {"co.uk", "org.uk", "me.uk", "com.au", "net.au", "org.au", "co.nz", "co.jp", "com.br", "co.za",
                      "com.mx", "com.tr", "co.in", "co.kr", "com.sg", "com.cn"}

# lego, the ACME client for Let's Encrypt. The release process fills in each archive's SHA-256 from the release's
# checksums file; while one is empty, the checksums file of the same release is used (integrity only).
LEGO_VERSION = "5.9.0"
LEGO_SHA256 = {
    "lego_v5.9.0_windows_amd64.zip": "",
    "lego_v5.9.0_windows_arm64.zip": "",
    "lego_v5.9.0_darwin_amd64.tar.gz": "",
    "lego_v5.9.0_darwin_arm64.tar.gz": "",
    "lego_v5.9.0_linux_amd64.tar.gz": "",
    "lego_v5.9.0_linux_arm64.tar.gz": "",
}
LE_TERMS = "https://letsencrypt.org/repository/"


class UpnpError(UserError):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


# ---------- state ----------
def _state_file():
    return os.path.join(config.home(), "data", "hosting.json")


def load_state():
    try:
        with open(_state_file(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(changes):
    st = load_state()
    for k, v in changes.items():
        if isinstance(v, dict) and isinstance(st.get(k), dict):
            st[k].update(v)
        else:
            st[k] = v
    os.makedirs(os.path.dirname(_state_file()), exist_ok=True)
    tmp = _state_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    fsutil.replace(tmp, _state_file())
    return st


# ---------- addresses ----------
def game_port(inst=None):
    inst = inst or config.instance()
    try:
        return int(props.read(inst.props_file).get("server-port") or 25565)
    except ValueError:
        return 25565


def lan_ips():
    out = set()
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")):
                    out.add(a.address)
    except Exception:
        pass
    if not out:
        ip = _route_ip("8.8.8.8")
        if ip:
            out.add(ip)
    return sorted(out)


def _route_ip(host):
    """The address of the interface this computer would use to reach host (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 9))
            return s.getsockname()[0]
    except OSError:
        return None


def _is_public(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_global and a not in ipaddress.ip_network("100.64.0.0/10")


def public_ip(max_age=600, timeout=4):
    st = load_state().get("public_ip") or {}
    if st.get("ip") and time.time() - st.get("at", 0) < max_age:
        return st["ip"]
    if time.time() - st.get("failed_at", 0) < 60:
        return st.get("ip") or ""
    for url in PUBLIC_IP_URLS:
        try:
            ip = net.fetch_text(url, timeout=timeout, retries=0).strip()
        except net.NetError:
            continue
        if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            save_state({"public_ip": {"ip": ip, "at": time.time(), "failed_at": 0}})
            return ip
    save_state({"public_ip": {"failed_at": time.time()}})
    return st.get("ip") or ""


# ---------- UPnP ----------
def _no_proxy_open(req, timeout):
    """Routers are on the LAN: never through a proxy."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)


def _http(url, data=None, headers=None, timeout=6):
    """(status, body) from a LAN device; a 500 with a SOAP fault is an answer, not an exception."""
    h = {"User-Agent": net.USER_AGENT}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
    try:
        with _no_proxy_open(req, timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise UpnpError(f"The router didn't answer at {urllib.parse.urlparse(url).netloc} ({getattr(e, 'reason', e)}).")


def msearch(st):
    return ("M-SEARCH * HTTP/1.1\r\n"
            f"HOST: {SSDP[0]}:{SSDP[1]}\r\n"
            'MAN: "ssdp:discover"\r\n'
            "MX: 2\r\n"
            f"ST: {st}\r\n\r\n").encode("ascii")


def parse_ssdp(data):
    """The headers of an SSDP answer, names in lower case."""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    out = {}
    for line in text.split("\r\n")[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def ssdp_discover(timeout=2.5):
    """LOCATION urls of the gateways that answer an SSDP search on the LAN."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as s:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.5)
        for st in SEARCH_TARGETS:
            try:
                s.sendto(msearch(st), SSDP)
            except OSError:
                pass
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, _ = s.recvfrom(65507)
            except socket.timeout:
                continue
            except OSError:
                break
            loc = parse_ssdp(data).get("location")
            if loc and loc not in found and loc.lower().startswith("http://"):
                found.append(loc)
    return found


def _local(tag):
    return tag.rsplit("}", 1)[-1]


class Gateway:
    def __init__(self, location, control_url, service_type, name="", local_ip=None):
        self.location, self.control_url, self.service_type, self.name = location, control_url, service_type, name
        self.local_ip = local_ip or _route_ip(urllib.parse.urlparse(location).hostname or "") or ""

    def __repr__(self):
        return f"Gateway({self.name!r}, {self.control_url!r}, {self.service_type!r})"


def gateway_from_location(location):
    """Reads the router's device description and finds its WAN connection service."""
    code, body = _http(location)
    if code != 200:
        raise UpnpError(f"The router's description page answered {code}.")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise UpnpError("The router's description isn't valid XML.")
    base = location
    name = ""
    for el in root.iter():
        t = _local(el.tag)
        if t == "URLBase" and (el.text or "").strip():
            base = el.text.strip()
        elif t == "friendlyName" and not name:
            name = (el.text or "").strip()
    services = {}
    for el in root.iter():
        if _local(el.tag) != "service":
            continue
        fields = {_local(c.tag): (c.text or "").strip() for c in el}
        if fields.get("serviceType") in WAN_SERVICES and fields.get("controlURL"):
            services.setdefault(fields["serviceType"], urllib.parse.urljoin(base, fields["controlURL"]))
    for st in WAN_SERVICES:
        if st in services:
            return Gateway(location, services[st], st, name)
    raise UpnpError("The router answered but offers no port forwarding service (UPnP may be limited on it).")


def discover(timeout=2.5):
    errors = []
    for loc in ssdp_discover(timeout):
        try:
            return gateway_from_location(loc)
        except UpnpError as e:
            errors.append(str(e))
    raise UpnpError("No router answered the UPnP search. UPnP may be off in the router's settings; turn it on "
                    "there, or forward the port by hand." + (f" ({errors[0]})" if errors else ""))


def _xml_escape(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def soap_body(service_type, action, args):
    inner = "".join(f"<{k}>{_xml_escape(v)}</{k}>" for k, v in args)
    return ('<?xml version="1.0"?>\r\n'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service_type}">{inner}</u:{action}>'
            "</s:Body></s:Envelope>").encode("utf-8")


def parse_soap(body, action):
    """The values of a SOAP answer as a dict; raises UpnpError with the router's error code on a fault."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise UpnpError(f"The router's answer to {action} isn't valid XML.")
    code = next((el.text for el in root.iter() if _local(el.tag) == "errorCode"), None)
    if code is not None:
        desc = next((el.text for el in root.iter() if _local(el.tag) == "errorDescription"), "") or ""
        raise UpnpError(f"The router refused {action}: {code} {desc}".strip(), int(code) if code.isdigit() else None)
    for el in root.iter():
        if _local(el.tag) == action + "Response":
            return {_local(c.tag): (c.text or "") for c in el}
    raise UpnpError(f"The router's answer to {action} was empty.")


def soap(gw, action, args=()):
    code, body = _http(gw.control_url, soap_body(gw.service_type, action, args), {
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{gw.service_type}#{action}"'})
    if code not in (200, 500):
        raise UpnpError(f"The router answered {action} with HTTP {code}.")
    return parse_soap(body, action)


def external_ip(gw):
    return soap(gw, "GetExternalIPAddress").get("NewExternalIPAddress", "")


def add_port_mapping(gw, port, proto="TCP", desc=DESCRIPTION, lease=0, internal_port=None):
    args = [("NewRemoteHost", ""), ("NewExternalPort", int(port)), ("NewProtocol", proto),
            ("NewInternalPort", int(internal_port or port)), ("NewInternalClient", gw.local_ip),
            ("NewEnabled", 1), ("NewPortMappingDescription", desc), ("NewLeaseDuration", int(lease))]
    try:
        soap(gw, "AddPortMapping", args)
        return int(lease)
    except UpnpError as e:
        if e.code == 718:
            raise UpnpError(f"Port {port} is already forwarded to another device on this network. Change it in the "
                            "router, or use another port.", 718)
        if lease == 0:                  # 725 OnlyPermanentLeasesSupported is the other way round; some want a lease
            return add_port_mapping(gw, port, proto, desc, LEASE_S, internal_port)
        raise


def delete_port_mapping(gw, port, proto="TCP"):
    soap(gw, "DeletePortMapping", [("NewRemoteHost", ""), ("NewExternalPort", int(port)), ("NewProtocol", proto)])


def _wanted_ports(inst=None):
    ports = [(game_port(inst), "TCP", DESCRIPTION)]
    p = config.load()["panel"]
    if p.get("https") and p.get("remote"):
        ports.append((int(p.get("https_port") or 8443), "TCP", "Steward panel (HTTPS)"))
    return ports


# ---------- safety ----------
def internet_safety(inst=None):
    """(ok, reason). Not ok while online-mode is off and the white-list isn't on."""
    inst = inst or config.instance()
    p = props.read(inst.props_file)
    online = (p.get("online-mode") or "true").strip().lower() != "false"
    wl = (p.get("white-list") or "false").strip().lower() == "true"
    if online:
        return True, ""
    if not wl:
        return False, ("online-mode is off, so the server doesn't check who players are: anyone on the internet "
                       "could join under any name, an op's included, and do whatever that player can. Turn the "
                       "white-list on (white-list=true and enforce-whitelist=true), or turn online-mode back on, "
                       "before opening the server to the internet.")
    return True, ("online-mode is off: the white-list only checks names, so anyone who knows a listed name can join "
                  "as that player. Turn online-mode on unless you know why it's off.")


# ---------- open and close ----------
def open_(inst=None, gw=None):
    """Forwards the game port (and the panel's HTTPS port when it's served to other devices) with UPnP."""
    inst = inst or config.instance()
    ok, why = internet_safety(inst)
    if not ok:
        raise UserError("Not opening the server to the internet: " + why)
    gw = gw or discover()
    done, warnings = [], ([why] if why else [])
    for port, proto, desc in _wanted_ports(inst):
        lease = add_port_mapping(gw, port, proto, desc)
        done.append({"port": port, "proto": proto, "lease": lease})
    try:
        ext = external_ip(gw)
    except UpnpError:
        ext = ""
    if ext and not _is_public(ext):
        warnings.append(f"The router's own internet address is {ext}, a shared or private one (often called CGNAT). "
                        "Forwarding on this router won't reach you from the internet; your provider may give you a "
                        "public address if you ask, or use a tunnel service.")
    save_state({"upnp": {"mapped": done, "router": gw.name, "control_url": gw.control_url, "service": gw.service_type,
                         "location": gw.location, "external_ip": ext, "at": time.time(), "error": ""}})
    if not config.get("hosting.upnp"):
        config.update({"hosting": {"upnp": True}})
    return {"router": gw.name, "mapped": done, "external_ip": ext, "warnings": warnings, "local_ip": gw.local_ip}


def _saved_gateway():
    u = load_state().get("upnp") or {}
    if u.get("control_url") and u.get("location"):
        return Gateway(u["location"], u["control_url"], u.get("service") or WAN_SERVICES[1], u.get("router") or "")
    return None


def close(gw=None):
    """Removes the forwards Steward made."""
    u = load_state().get("upnp") or {}
    mapped = u.get("mapped") or [{"port": p, "proto": pr} for p, pr, _ in _wanted_ports()]
    gw = gw or _saved_gateway() or discover()
    errors = []
    for m in mapped:
        try:
            delete_port_mapping(gw, m["port"], m.get("proto") or "TCP")
        except UpnpError as e:
            if e.code != 714:           # NoSuchEntryInArray: already gone
                errors.append(str(e))
    save_state({"upnp": {"mapped": [], "at": time.time(), "error": "; ".join(errors)}})
    if config.get("hosting.upnp"):
        config.update({"hosting": {"upnp": False}})
    return {"removed": mapped, "errors": errors}


# ---------- dynamic DNS ----------
def ddns_token(provider):
    return keys.read(f"ddns_{provider}")


def set_ddns_token(provider, token):
    if provider not in DDNS_PROVIDERS:
        raise UserError(f"Unknown dynamic DNS provider. Steward knows {', '.join(DDNS_PROVIDERS)}.")
    token = (token or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-.]{8,200}", token):
        raise UserError("That doesn't look like a token.")
    keys.write(f"ddns_{provider}", token)


def split_domain(domain):
    """(host, zone) for a name: mc.example.com -> ("mc", "example.com"); example.com -> ("@", "example.com")."""
    parts = domain.lower().strip(".").split(".")
    n = 3 if ".".join(parts[-2:]) in TWO_LEVEL_SUFFIXES else 2
    if len(parts) <= n:
        return "@", ".".join(parts)
    return ".".join(parts[:-n]), ".".join(parts[-n:])


def duckdns_url(domain, token, ip):
    sub = domain.lower()
    if sub.endswith(".duckdns.org"):
        sub = sub[: -len(".duckdns.org")]
    return "https://www.duckdns.org/update?" + urllib.parse.urlencode({"domains": sub, "token": token, "ip": ip})


def namecheap_url(domain, password, ip):
    host, zone = split_domain(domain)
    return "https://dynamicdns.park-your-domain.com/update?" + urllib.parse.urlencode(
        {"host": host, "domain": zone, "password": password, "ip": ip})


def _cloudflare(domain, token, ip):
    h = {"Authorization": f"Bearer {token}"}
    parts = domain.lower().strip(".").split(".")
    zone = None
    for i in range(0, len(parts) - 1):
        cand = ".".join(parts[i:])
        d = net.fetch_json(f"{CLOUDFLARE}/zones?" + urllib.parse.urlencode({"name": cand}), h)
        if d.get("result"):
            zone = d["result"][0]["id"]
            break
    if not zone:
        raise UserError(f"Cloudflare has no zone for {domain} that this token can see (it needs Zone Read and DNS "
                        "Edit).")
    recs = net.fetch_json(f"{CLOUDFLARE}/zones/{zone}/dns_records?" + urllib.parse.urlencode(
        {"type": "A", "name": domain}), h).get("result") or []
    body = {"type": "A", "name": domain, "content": ip, "ttl": 1, "proxied": False}
    if recs:
        if recs[0].get("content") == ip:
            return True
        d = net.fetch_json(f"{CLOUDFLARE}/zones/{zone}/dns_records/{recs[0]['id']}", h, data=body, method="PUT")
    else:
        d = net.fetch_json(f"{CLOUDFLARE}/zones/{zone}/dns_records", h, data=body, method="POST")
    if not d.get("success"):
        raise UserError("Cloudflare refused the update: " + "; ".join(e.get("message", "") for e in d.get("errors") or []))
    return True


def ddns_update(force=False, ip=None):
    """Points the dynamic DNS name at this network's public IP. Returns a plain-words result."""
    d = config.load()["hosting"].get("ddns") or {}
    provider, domain = d.get("provider") or "", (d.get("domain") or "").strip()
    if not provider:
        return "Dynamic DNS is off."
    if not domain:
        raise UserError("Set the dynamic DNS domain first.")
    token = ddns_token(provider)
    if not token:
        raise UserError(f"Save the {provider} token first, on the panel's Hosting page or with  "
                        f"steward hosting ddns token {provider}")
    ip = ip or public_ip(max_age=60)
    if not ip:
        raise UserError("Couldn't find this network's public IP.")
    last = load_state().get("ddns") or {}
    if not force and last.get("ip") == ip and last.get("domain") == domain and time.time() - last.get("at", 0) < 86400:
        return f"{domain} already points at {ip}."
    try:
        if provider == "duckdns":
            reply = net.fetch_text(duckdns_url(domain, token, ip)).strip()
            if not reply.startswith("OK"):
                raise UserError("DuckDNS refused the update (check the domain and token).")
        elif provider == "namecheap":
            reply = net.fetch_text(namecheap_url(domain, token, ip))
            m = re.search(r"<ErrCount>(\d+)</ErrCount>", reply)
            if not m or m.group(1) != "0":
                err = re.findall(r"<Err1>(.*?)</Err1>", reply)
                raise UserError("Namecheap refused the update: " + (err[0] if err else "no details"))
        elif provider == "cloudflare":
            _cloudflare(domain, token, ip)
        else:
            raise UserError("Unknown dynamic DNS provider.")
    except UserError as e:
        save_state({"ddns": {"error": str(e), "tried": time.time()}})
        raise
    save_state({"ddns": {"ip": ip, "domain": domain, "provider": provider, "at": time.time(), "error": ""}})
    return f"{domain} now points at {ip}."


# ---------- Let's Encrypt with lego ----------
def _lego_asset():
    os_ = "windows" if WIN else "darwin" if sys.platform == "darwin" else "linux"
    m = platform.machine().lower()
    arch = "arm64" if m in ("arm64", "aarch64") else "amd64"
    ext = "zip" if WIN else "tar.gz"
    return f"lego_v{LEGO_VERSION}_{os_}_{arch}.{ext}"


def lego_path():
    return os.path.join(config.runtime_dir(), "lego", "lego.exe" if WIN else "lego")


def ensure_lego(progress=None):
    exe = lego_path()
    marker = os.path.join(os.path.dirname(exe), "version.txt")
    try:
        with open(marker, encoding="utf-8") as f:
            current = f.read().strip()
        if os.path.isfile(exe) and current == LEGO_VERSION:
            return exe
    except OSError:
        pass
    asset = _lego_asset()
    base = f"https://github.com/go-acme/lego/releases/download/v{LEGO_VERSION}/"
    sha = LEGO_SHA256.get(asset) or ""
    if not sha:
        sums = net.fetch_text(base + f"lego_{LEGO_VERSION}_checksums.txt")
        sha = next((ln.split()[0] for ln in sums.splitlines() if ln.strip().endswith(asset)), "")
        if not sha:
            raise UserError(f"lego {LEGO_VERSION} has no checksum for {asset}.")
    d = os.path.dirname(exe)
    os.makedirs(d, exist_ok=True)
    archive = os.path.join(d, asset)
    util.report(progress, None, f"Downloading lego {LEGO_VERSION}")
    net.download(base + asset, archive, sha256=sha)
    tmp = os.path.join(d, ".unpack")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (util.extract_zip if asset.endswith(".zip") else util.extract_tar)(archive, tmp)
        src = os.path.join(tmp, os.path.basename(exe))
        if not os.path.isfile(src):
            raise UserError("The lego download didn't contain the lego program.")
        shutil.move(src, exe)
        if not WIN:
            os.chmod(exe, 0o755)
        util.clear_quarantine(exe)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(LEGO_VERSION)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        os.remove(archive)
    return exe


def cert_paths():
    d = os.path.join(config.secrets_dir(), "tls")
    return os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")


def cert_expiry(path):
    """When the certificate in path expires (a UTC datetime), or None."""
    try:
        info = ssl._ssl._test_decode_cert(path)       # noqa: SLF001 - the standard library's own PEM reader
        return datetime.datetime.fromtimestamp(ssl.cert_time_to_seconds(info["notAfter"]), datetime.timezone.utc)
    except Exception:
        return None


def cert_status():
    cert, _ = cert_paths()
    exp = cert_expiry(cert)
    self_signed = os.path.exists(os.path.join(os.path.dirname(cert), "self_signed"))
    out = {"present": bool(exp), "self_signed": self_signed}
    if exp:
        out["expires"] = exp.strftime("%Y-%m-%d")
        out["days_left"] = int((exp - datetime.datetime.now(datetime.timezone.utc)).total_seconds() // 86400)
    return out


def lego_command(exe, domain, lego_dir, method="http"):
    cmd = [exe, "--log.format", "text", "run", "--accept-tos", "--account-id", "steward", "--path", lego_dir,
           "--domains", domain]
    cmd += ["--http", "--http.address", ":80"] if method == "http" else ["--tls", "--tls.address", ":443"]
    return cmd + ["--renew-days", "30", "--no-random-sleep"]


def cert(force=False, method="http", progress=None):
    """Gets a Let's Encrypt certificate for hosting.public_address, or renews it under 30 days left."""
    h = config.load()["hosting"]
    domain = (h.get("public_address") or "").strip().lower()
    if not domain or re.fullmatch(r"[\d.:\[\]]+", domain):
        raise UserError("Let's Encrypt needs a domain name in the public address (not an IP address).")
    if not h.get("lets_encrypt_terms_accepted"):
        raise UserError("Let's Encrypt asks you to accept its Subscriber Agreement first "
                        f"({LE_TERMS}): tick \"I accept\" on the panel's Hosting page, or run  "
                        "steward hosting cert --accept-terms .")
    st = cert_status()
    if not force and st["present"] and not st["self_signed"] and st.get("days_left", 0) > 30 and \
            (load_state().get("cert") or {}).get("domain") == domain:
        return f"The certificate for {domain} is good for {st['days_left']} more days."
    exe = ensure_lego(progress)
    lego_dir = os.path.join(config.secrets_dir(), "lego")
    os.makedirs(lego_dir, exist_ok=True)
    port = 80 if method == "http" else 443
    gw, mapped = None, False
    if config.get("hosting.upnp"):
        try:
            gw = _saved_gateway() or discover()
            add_port_mapping(gw, port, "TCP", "Steward certificate check")
            mapped = True
        except UpnpError as e:
            util.report(progress, None, f"Couldn't forward port {port} with UPnP ({e}); it has to be forwarded by hand.")
    try:
        kw = {"creationflags": 0x08000000} if WIN else {}
        r = subprocess.run(lego_command(exe, domain, lego_dir, method), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, **kw)
    finally:
        if mapped:
            try:
                delete_port_mapping(gw, port, "TCP")
            except UpnpError:
                pass
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        save_state({"cert": {"error": out[-500:], "tried": time.time()}})
        raise UserError(f"Let's Encrypt didn't give a certificate for {domain}. It has to reach this computer on "
                        f"port {port} at that name. lego said: {out.splitlines()[-1] if out else r.returncode}")
    src_cert = os.path.join(lego_dir, "certificates", domain + ".crt")
    src_key = os.path.join(lego_dir, "certificates", domain + ".key")
    if not (os.path.exists(src_cert) and os.path.exists(src_key)):
        raise UserError("lego finished but left no certificate.")
    install_cert(src_cert, src_key)
    save_state({"cert": {"domain": domain, "at": time.time(), "error": ""}})
    exp = cert_status().get("expires", "?")
    return f"Certificate for {domain} in place, valid until {exp}. The panel picks it up by itself."


def install_cert(src_cert, src_key):
    """Puts a certificate and key where the panel reads them, and marks it as not self-signed."""
    cert, key = cert_paths()
    d = os.path.dirname(cert)
    os.makedirs(d, exist_ok=True)
    with open(src_cert, "rb") as f:
        cert_data = f.read()
    with open(src_key, "rb") as f:
        key_data = f.read()
    for path, data, private in ((key, key_data, True), (cert, cert_data, False)):
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        fsutil.replace(tmp, path)
        if private and WIN:
            keys.restrict_windows(path)
    try:
        os.remove(os.path.join(d, "self_signed"))
    except OSError:
        pass


# ---------- firewall ----------
def firewall_commands(inst=None):
    """Commands (to run as administrator) that let the forwarded ports through this computer's firewall."""
    ports = [p for p, _, _ in _wanted_ports(inst)]
    if WIN:
        return [f'netsh advfirewall firewall add rule name="Steward port {p}" dir=in action=allow protocol=TCP '
                f"localport={p}" for p in ports]
    if sys.platform == "darwin":
        return []          # macOS asks once per program; allow Java when it asks
    if shutil.which("ufw"):
        return [f"sudo ufw allow {p}/tcp" for p in ports]
    if shutil.which("firewall-cmd"):
        return [f"sudo firewall-cmd --permanent --add-port={p}/tcp" for p in ports] + ["sudo firewall-cmd --reload"]
    return []


# ---------- status ----------
def panel_urls():
    s = config.load()
    p = s["panel"]
    urls = [f"http://127.0.0.1:{p['port']}"]
    ips = lan_ips()
    if p.get("remote"):
        urls += [f"http://{ip}:{p['port']}" for ip in ips]
    if p.get("https"):
        try:
            from steward.panel import tls
            running = tls.STATUS.get("running")
        except Exception:
            running = False
        if running:
            urls += [f"https://{h}:{p['https_port']}" for h in ["127.0.0.1"] + (ips if p.get("remote") else [])]
            pub = s["hosting"].get("public_address")
            if pub and p.get("remote"):
                urls.append(f"https://{pub}:{p['https_port']}")
    return urls


def status(inst=None, refresh_ip=False):
    """Everything the Hosting page shows. Reads only this computer unless refresh_ip (the public IP is refreshed by
    tick() in the background, so the panel never waits on the internet)."""
    inst = inst or config.instance()
    s = config.load()
    h, st = s["hosting"], load_state()
    port = game_port(inst)
    pub = public_ip() if refresh_ip else (st.get("public_ip") or {}).get("ip", "")
    u = st.get("upnp") or {}
    if h.get("upnp") or u.get("mapped"):
        upnp = {"on": bool(h.get("upnp")),
                "forwarded": ", ".join(f"{m['port']}/{m.get('proto', 'TCP')}" for m in u.get("mapped") or []) or "none yet",
                "router": u.get("router") or "", "error": u.get("error") or ""}
    else:
        upnp = False
    d, dd = h.get("ddns") or {}, st.get("ddns") or {}
    ddns = ""
    if d.get("provider"):
        ddns = {"provider": d["provider"], "domain": d.get("domain") or "",
                "points_at": dd.get("ip") if dd.get("domain") == d.get("domain") else "",
                "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(dd["at"])) if dd.get("at") else "",
                "token": "saved" if ddns_token(d["provider"]) else "missing", "error": dd.get("error") or ""}
    address = h.get("public_address") or (d.get("domain") if d.get("provider") else "") or pub
    warnings = []
    ok, why = internet_safety(inst)
    if why:
        warnings.append(why)
    ext = u.get("external_ip")
    if ext and not _is_public(ext):
        warnings.append(f"The router's internet address ({ext}) is shared or private (CGNAT): port forwarding "
                        "won't reach this computer from outside.")
    return {"lan_ips": lan_ips(), "public_ip": pub, "game_port": port, "upnp": upnp, "ddns": ddns,
            "public_address": (f"{address}:{port}" if address and port != 25565 else address) or "",
            "panel_urls": panel_urls(), "certificate": cert_status(), "warnings": warnings,
            "safe_to_open": ok, "firewall": firewall_commands(inst)}


# ---------- the background tick ----------
def tick():
    """Called by the background process every few minutes. Never raises; returns what it did."""
    did = []
    try:
        public_ip()
    except Exception:           # noqa: BLE001
        pass
    h, st = config.load()["hosting"], load_state()
    now = time.time()
    u = st.get("upnp") or {}
    try:
        if h.get("upnp") and (not u.get("mapped") or now - u.get("at", 0) > 3600):
            r = open_()
            did.append(f"port forward: {', '.join(str(m['port']) for m in r['mapped'])}")
        elif not h.get("upnp") and u.get("mapped"):
            close()
            did.append("port forward removed")
    except Exception as e:      # noqa: BLE001
        save_state({"upnp": {"error": str(e), "at": now}})
        did.append(f"port forward failed: {e}")
    d = h.get("ddns") or {}
    every = max(5, int(d.get("every_min") or 15)) * 60
    if d.get("provider") and now - max((st.get("ddns") or {}).get("at", 0), (st.get("ddns") or {}).get("tried", 0)) > every:
        try:
            did.append(ddns_update())
        except Exception as e:  # noqa: BLE001
            did.append(f"dynamic DNS failed: {e}")
    c = st.get("cert") or {}
    if h.get("lets_encrypt") and h.get("lets_encrypt_terms_accepted") and \
            now - max(c.get("at", 0), c.get("tried", 0)) > 86400:
        try:
            did.append(cert())
        except Exception as e:  # noqa: BLE001
            save_state({"cert": {"error": str(e), "tried": now}})
            did.append(f"certificate failed: {e}")
    return did


# ---------- command line ----------
def _cert_text(c):
    if not isinstance(c, dict):
        return str(c or "none")
    if not c.get("present"):
        return "none (the panel uses plain HTTP)"
    who = "made by Steward (browsers warn once)" if c.get("self_signed") else "Let's Encrypt"
    return who + (f", valid until {c['expires']}" if c.get("expires") else "")


def _print_status(stt):
    print(f"Game port:         {stt['game_port']}")
    port = stt["game_port"]
    print(f"On this network:   {', '.join(f'{ip}:{port}' for ip in stt['lan_ips']) or '-'}")
    print(f"Public IP:         {stt['public_ip'] or '-'}")
    print(f"Address for friends: {stt['public_address'] or 'not set'}")
    print(f"Port forward:      {stt['upnp'] or 'off'}")
    print(f"Dynamic DNS:       {stt['ddns'] or 'off'}")
    print(f"Certificate:       {_cert_text(stt['certificate'])}")
    for w in stt["warnings"]:
        print("Warning: " + w)
    print("Panel: " + ", ".join(stt["panel_urls"]))


def main(args):
    args = list(args or [])
    cmd = args[0] if args else "status"
    try:
        if cmd == "status":
            _print_status(status(refresh_ip=True))
            return 0
        if cmd == "open":
            r = open_()
            print(f"Forwarded {', '.join(str(m['port']) + '/' + m['proto'] for m in r['mapped'])} to "
                  f"{r['local_ip']} on {r['router'] or 'the router'}.")
            if r["external_ip"]:
                print(f"Friends can join at {r['external_ip']}" + (f":{game_port()}" if game_port() != 25565 else ""))
            for w in r["warnings"]:
                print("Warning: " + w)
            fw = firewall_commands()
            if fw:
                print("\nThis computer's firewall may still block it. Run these in a terminal opened as administrator:")
                print("\n".join("  " + c for c in fw))
            return 0
        if cmd == "close":
            r = close()
            print("Removed the port forwards." if not r["errors"] else "Some forwards couldn't be removed: "
                  + "; ".join(r["errors"]))
            return 0 if not r["errors"] else 1
        if cmd == "ddns":
            if len(args) >= 3 and args[1] == "token":
                import getpass
                set_ddns_token(args[2], getpass.getpass(f"{args[2]} token or password (not shown): "))
                print("Saved in Steward's secrets folder.")
                return 0
            print(ddns_update(force=True))
            return 0
        if cmd == "cert":
            if "--accept-terms" in args:
                print(f"Let's Encrypt's Subscriber Agreement: {LE_TERMS}")
                if input('Type "I accept" to accept it: ').strip().lower() != "i accept":
                    print("Not accepted.")
                    return 1
                config.update({"hosting": {"lets_encrypt_terms_accepted": time.strftime("%Y-%m-%d")}})
            print(cert(force="--force" in args, method="tls" if "--tls" in args else "http",
                       progress=lambda f, m: m and print(m)))
            return 0
        if cmd == "firewall":
            fw = firewall_commands()
            print("\n".join(fw) if fw else "Nothing to run here: allow Java when the system asks, if it does.")
            return 0
    except UserError as e:
        print(e)
        return 1
    print(__doc__)
    return 2
