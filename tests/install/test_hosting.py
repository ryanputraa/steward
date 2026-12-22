import http.server
import json
import os
import threading

import pytest

from steward import config, hosting
from steward.install import keys
from steward.install.net import UserError

DESC = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <specVersion><major>1</major><minor>0</minor></specVersion>
 <device>
  <deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
  <friendlyName>Home Router</friendlyName>
  <deviceList><device>
   <deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType>
   <deviceList><device>
    <deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType>
    <serviceList><service>
     <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
     <serviceId>urn:upnp-org:serviceId:WANIPConn1</serviceId>
     <controlURL>/ctl/IPConn</controlURL>
     <eventSubURL>/evt/IPConn</eventSubURL>
     <SCPDURL>/WANIPCn.xml</SCPDURL>
    </service></serviceList>
   </device></deviceList>
  </device></deviceList>
 </device>
</root>"""

FAULT = """<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body><s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>
<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>{code}</errorCode><errorDescription>{desc}</errorDescription></UPnPError>
</detail></s:Fault></s:Body></s:Envelope>"""


def ok(action, inner=""):
    return (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
            f'<u:{action}Response xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1">{inner}'
            f"</u:{action}Response></s:Body></s:Envelope>")


class Router:
    """A fake IGD on 127.0.0.1: serves the description and answers SOAP like miniupnpd."""

    def __init__(self):
        self.calls, self.mappings = [], {}
        self.refuse_permanent = False
        self.external = "203.0.113.7"
        router = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/rootDesc.xml":
                    return self._send(200, DESC)
                self._send(404, "")

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                action = self.headers["SOAPAction"].strip('"').split("#")[1]
                router.calls.append({"action": action, "body": body, "soapaction": self.headers["SOAPAction"],
                                     "ctype": self.headers["Content-Type"], "path": self.path})
                if action == "GetExternalIPAddress":
                    return self._send(200, ok(action, f"<NewExternalIPAddress>{router.external}</NewExternalIPAddress>"))
                if action == "AddPortMapping":
                    port = int(body.split("<NewExternalPort>")[1].split("<")[0])
                    lease = int(body.split("<NewLeaseDuration>")[1].split("<")[0])
                    if port in router.mappings:
                        return self._send(500, FAULT.format(code=718, desc="ConflictInMappingEntry"))
                    if router.refuse_permanent and lease == 0:
                        return self._send(500, FAULT.format(code=725, desc="OnlyPermanentLeasesSupported"))
                    router.mappings[port] = lease
                    return self._send(200, ok(action))
                if action == "DeletePortMapping":
                    port = int(body.split("<NewExternalPort>")[1].split("<")[0])
                    if router.mappings.pop(port, None) is None:
                        return self._send(500, FAULT.format(code=714, desc="NoSuchEntryInArray"))
                    return self._send(200, ok(action))
                self._send(500, FAULT.format(code=401, desc="Invalid Action"))

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/rootDesc.xml"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


@pytest.fixture
def router():
    r = Router()
    yield r
    r.stop()


@pytest.fixture
def server_home(home):
    srv = home / "servers" / "main"
    srv.mkdir(parents=True)
    (srv / "server.properties").write_text("server-port=25565\nonline-mode=true\nwhite-list=true\n")
    return srv


def test_ssdp_request_and_answer_parsing():
    req = hosting.msearch("urn:schemas-upnp-org:device:InternetGatewayDevice:1").decode()
    assert req.startswith("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n")
    assert 'MAN: "ssdp:discover"' in req and req.endswith("\r\n\r\n")
    h = hosting.parse_ssdp(b"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nLocation: http://192.168.1.1:5000/rootDesc.xml"
                           b"\r\nST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n")
    assert h["location"] == "http://192.168.1.1:5000/rootDesc.xml"


def test_soap_body_escapes_values():
    body = hosting.soap_body("urn:schemas-upnp-org:service:WANIPConnection:1", "AddPortMapping",
                             [("NewPortMappingDescription", "a<b&c")]).decode()
    assert '<u:AddPortMapping xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1">' in body
    assert "a&lt;b&amp;c" in body


def test_gateway_discovery_mapping_and_removal(router, server_home):
    gw = hosting.gateway_from_location(router.url)
    assert gw.name == "Home Router"
    assert gw.control_url == router.url.replace("/rootDesc.xml", "/ctl/IPConn")
    assert gw.service_type == "urn:schemas-upnp-org:service:WANIPConnection:1"
    assert gw.local_ip == "127.0.0.1"
    assert hosting.external_ip(gw) == "203.0.113.7"
    r = hosting.open_(gw=gw)
    assert r["mapped"] == [{"port": 25565, "proto": "TCP", "lease": 0}] and r["external_ip"] == "203.0.113.7"
    add = next(c for c in router.calls if c["action"] == "AddPortMapping")
    assert add["soapaction"] == '"urn:schemas-upnp-org:service:WANIPConnection:1#AddPortMapping"'
    assert add["ctype"].startswith("text/xml") and add["path"] == "/ctl/IPConn"
    for frag in ("<NewExternalPort>25565</NewExternalPort>", "<NewProtocol>TCP</NewProtocol>",
                 "<NewInternalPort>25565</NewInternalPort>", "<NewInternalClient>127.0.0.1</NewInternalClient>",
                 "<NewEnabled>1</NewEnabled>", "<NewRemoteHost></NewRemoteHost>"):
        assert frag in add["body"]
    assert config.get("hosting.upnp") is True
    st = hosting.status(refresh_ip=False)
    assert st["upnp"]["forwarded"] == "25565/TCP" and st["upnp"]["router"] == "Home Router"
    # removal uses the saved gateway, without searching again
    out = hosting.close()
    assert out["errors"] == [] and router.mappings == {}
    assert config.get("hosting.upnp") is False


def test_conflict_and_lease_fallback(router, server_home):
    gw = hosting.gateway_from_location(router.url)
    router.refuse_permanent = True
    assert hosting.add_port_mapping(gw, 25565) == hosting.LEASE_S
    with pytest.raises(UserError, match="already forwarded to another device"):
        hosting.add_port_mapping(gw, 25565)


def test_cgnat_warning(router, server_home):
    router.external = "100.72.1.2"
    r = hosting.open_(gw=hosting.gateway_from_location(router.url))
    assert any("CGNAT" in w for w in r["warnings"])


def test_offline_mode_without_whitelist_is_not_opened(router, server_home):
    (server_home / "server.properties").write_text("online-mode=false\nwhite-list=false\n")
    with pytest.raises(UserError, match="anyone on the internet"):
        hosting.open_(gw=hosting.gateway_from_location(router.url))
    assert router.mappings == {}
    (server_home / "server.properties").write_text("online-mode=false\nwhite-list=true\n")
    r = hosting.open_(gw=hosting.gateway_from_location(router.url))
    assert r["mapped"] and "only checks names" in r["warnings"][0]


def test_panel_https_port_forwarded_only_when_served(router, server_home):
    config.update({"panel": {"https": True, "remote": True, "https_port": 8443}})
    r = hosting.open_(gw=hosting.gateway_from_location(router.url))
    assert [m["port"] for m in r["mapped"]] == [25565, 8443]


# ---------- dynamic DNS ----------
def test_ddns_urls():
    assert hosting.duckdns_url("myserver.duckdns.org", "tok-123", "203.0.113.7") == \
        "https://www.duckdns.org/update?domains=myserver&token=tok-123&ip=203.0.113.7"
    assert hosting.namecheap_url("mc.example.com", "pw", "203.0.113.7") == \
        "https://dynamicdns.park-your-domain.com/update?host=mc&domain=example.com&password=pw&ip=203.0.113.7"
    assert hosting.split_domain("example.com") == ("@", "example.com")
    assert hosting.split_domain("a.b.example.co.uk") == ("a.b", "example.co.uk")


def test_ddns_update_duckdns(fakenet, server_home):
    config.update({"hosting": {"ddns": {"provider": "duckdns", "domain": "myserver.duckdns.org"}}})
    with pytest.raises(UserError, match="token"):
        hosting.ddns_update(ip="203.0.113.7")
    hosting.set_ddns_token("duckdns", "abcdef12-3456")
    fakenet.add("https://www.duckdns.org/update?domains=myserver&token=abcdef12-3456&ip=203.0.113.7", "OK")
    assert "now points at 203.0.113.7" in hosting.ddns_update(ip="203.0.113.7")
    assert "already points" in hosting.ddns_update(ip="203.0.113.7")          # no second request
    assert len([u for u in fakenet.urls() if "duckdns" in u]) == 1
    st = hosting.status(refresh_ip=False)
    assert st["ddns"]["points_at"] == "203.0.113.7" and st["ddns"]["token"] == "saved"
    assert st["public_address"] == "myserver.duckdns.org"


def test_ddns_update_namecheap_error(fakenet, server_home):
    config.update({"hosting": {"ddns": {"provider": "namecheap", "domain": "mc.example.com"}}})
    hosting.set_ddns_token("namecheap", "0123456789abcdef")
    fakenet.add(hosting.namecheap_url("mc.example.com", "0123456789abcdef", "203.0.113.7"),
                "<interface-response><ErrCount>1</ErrCount><errors><Err1>Passwords do not match</Err1></errors>"
                "</interface-response>")
    with pytest.raises(UserError, match="Passwords do not match"):
        hosting.ddns_update(ip="203.0.113.7")
    assert "Passwords" in hosting.load_state()["ddns"]["error"]


def test_ddns_update_cloudflare(fakenet, server_home):
    config.update({"hosting": {"ddns": {"provider": "cloudflare", "domain": "mc.example.com"}}})
    hosting.set_ddns_token("cloudflare", "cf_token_0123456789")
    cf = "https://api.cloudflare.com/client/v4"
    fakenet.add(f"{cf}/zones?name=mc.example.com", {"success": True, "result": []})
    fakenet.add(f"{cf}/zones?name=example.com", {"success": True, "result": [{"id": "Z1", "name": "example.com"}]})
    fakenet.add(f"{cf}/zones/Z1/dns_records?type=A&name=mc.example.com",
                {"success": True, "result": [{"id": "R1", "content": "198.51.100.1"}]})
    fakenet.add(f"{cf}/zones/Z1/dns_records/R1", {"success": True, "result": {}})
    hosting.ddns_update(ip="203.0.113.7")
    put = fakenet.requests[-1]
    assert put.get_method() == "PUT" and put.get_header("Authorization") == "Bearer cf_token_0123456789"
    assert json.loads(put.data) == {"type": "A", "name": "mc.example.com", "content": "203.0.113.7", "ttl": 1,
                                    "proxied": False}


def test_ddns_token_is_a_secret(server_home):
    hosting.set_ddns_token("duckdns", "abcdef12-3456")
    p = keys.path("ddns_duckdns")
    if os.name != "nt":
        assert oct(os.stat(p).st_mode & 0o777) == "0o600"
    with pytest.raises(UserError):
        hosting.set_ddns_token("noip", "abcdef12-3456")


# ---------- certificate, firewall, status ----------
def test_cert_needs_a_domain_and_the_terms(server_home):
    config.update({"hosting": {"public_address": "203.0.113.7"}})
    with pytest.raises(UserError, match="domain name"):
        hosting.cert()
    config.update({"hosting": {"public_address": "mc.example.com"}})
    with pytest.raises(UserError, match="Subscriber Agreement"):
        hosting.cert()


def test_lego_command_and_asset():
    cmd = hosting.lego_command("/x/lego", "mc.example.com", "/s/lego")
    assert cmd[cmd.index("--domains") + 1] == "mc.example.com" and "--http" in cmd and ":80" in cmd
    assert "--renew-days" in cmd and cmd[cmd.index("--renew-days") + 1] == "30"
    assert hosting._lego_asset() in hosting.LEGO_SHA256


def test_install_cert_replaces_the_self_signed_one(server_home, tmp_path):
    from steward.panel import tls
    cert, key = tls.paths()
    os.makedirs(os.path.dirname(cert))
    open(os.path.join(os.path.dirname(cert), "self_signed"), "w").write("made by Steward\n")
    (tmp_path / "c.crt").write_text("CERT")
    (tmp_path / "c.key").write_text("KEY")
    hosting.install_cert(str(tmp_path / "c.crt"), str(tmp_path / "c.key"))
    assert open(cert).read() == "CERT" and open(key).read() == "KEY"
    assert not tls.self_signed()
    if os.name != "nt":
        assert os.stat(key).st_mode & 0o077 == 0


def test_firewall_commands_on_windows(server_home, monkeypatch):
    monkeypatch.setattr(hosting, "WIN", True)
    cmds = hosting.firewall_commands()
    assert cmds == ['netsh advfirewall firewall add rule name="Steward port 25565" dir=in action=allow '
                    'protocol=TCP localport=25565']


def test_status_shape(fakenet, server_home):
    fakenet.add("https://api.ipify.org", "203.0.113.7")
    assert hosting.status()["public_ip"] == ""          # the panel never waits on the internet
    assert fakenet.urls() == []
    st = hosting.status(refresh_ip=True)
    for k in ("lan_ips", "public_ip", "game_port", "upnp", "ddns", "public_address", "panel_urls"):
        assert k in st
    assert st["public_ip"] == "203.0.113.7" and st["game_port"] == 25565 and st["upnp"] is False
    assert st["public_address"] == "203.0.113.7" and st["safe_to_open"] is True
    assert st["panel_urls"][0].startswith("http://127.0.0.1:")
    hosting.status(refresh_ip=True)                    # cached: no second lookup
    assert hosting.status()["public_ip"] == "203.0.113.7"
    assert fakenet.urls().count("https://api.ipify.org") == 1


def test_tick_never_raises(server_home, monkeypatch):
    config.update({"hosting": {"upnp": True, "ddns": {"provider": "duckdns", "domain": "x.duckdns.org"}}})
    monkeypatch.setattr(hosting, "discover", lambda timeout=2.5: (_ for _ in ()).throw(hosting.UpnpError("no router")))
    monkeypatch.setattr(hosting, "public_ip", lambda **k: "203.0.113.7")
    did = hosting.tick()
    assert any("port forward failed" in d for d in did) and any("dynamic DNS failed" in d for d in did)
