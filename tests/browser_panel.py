"""Exercise the panel with fictional activity in an isolated, offline browser."""

import mimetypes
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

root = Path("custom_components/ip_access/frontend").absolute()


def serve(route):
    name = route.request.url.split("/")[-1]
    if name == "":
        route.fulfill(
            content_type="text/html",
            body="""<!doctype html><html lang="en"><meta charset="UTF-8">
<style>body{margin:0;height:100vh;--primary-text-color:#14273a;--primary-color:#067ed2;--card-background-color:white;--primary-background-color:#f1f5f9;--divider-color:#dce5ef;--secondary-text-color:#52667a;--primary-font-family:Arial;}
ha-icon{width:20px}</style><body><ip-access-panel></ip-access-panel><script type=module src="/panel.js"></script>""",
        )
    else:
        assert (root / name).exists(), name
        route.fulfill(path=root / name, content_type=mimetypes.guess_type(name)[0])


with sync_playwright() as pl:
    b = pl.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    p = b.new_page(viewport={"width": 1280, "height": 930})
    errs = []
    p.on("pageerror", lambda err: errs.append(str(err)))
    p.route("**/*", serve)
    p.goto("https://panel.test/")
    p.evaluate("""async () => {
      customElements.define("ha-icon",class extends HTMLElement {connectedCallback(){this.textContent="◉"}})
      customElements.define("ha-menu-button",class extends HTMLElement {connectedCallback(){this.textContent="☰"}})
      await customElements.whenDefined("ip-access-panel");
      window.panel=document.querySelector("ip-access-panel");
      const locations=[["Seattle","United States",47.6,-122.3],["Berlin","Germany",52.52,13.4],["Tokyo","Japan",35.7,139.7],["Sydney","Australia",-33.9,151.2],["Chicago","United States",41.88,-87.63],["Bogotá","Colombia",4.6,-74.1]];
      const events=["new_session_created","invalid_auth_detected","new_source_ip","ip_ban_added","ip_ban_removed"];
      window.rows=Array.from({length:34},(_,i)=>{
        const [city,country,x,y]=locations[i%6];
        return {time:new Date(Date.now()-i*3600000).toISOString(),ip:'203.0.113.'+(i+1),username:i%5===1?null:(i===32?'<img src=x>':i%5===0?'Alex':null),
        scope:'public',client_host:i===0?'app.example.org':null,kind:events[i%5],new_ip:i===0,city,country,latitude:String(x),longitude:String(y),network_organization:"Example Network", client:'Firefox', operating_system:'Linux'}
      });
      rows[3]={scope:'local',kind:'new_source_ip',ip:'10.0.0.1',time:rows[3].time};delete rows[7].latitude;
      window.response={healthy:true,map_enabled:true,warnings_enabled:true,days:30,blocked:2,limit:1000,sessions:8,sources_24h:13,invalid_24h:5,version:'x',rows};
      window.ha={user:{id:"one",is_admin:true},connected:true,config:{time_zone:"America/New_York"},language:"en-US",callWS:async m=>window.response};
      panel.hass=ha
    }""")
    p.wait_for_selector("summary", timeout=2500)
    p.evaluate("document.fonts.ready")

    if os.getenv("IP_ACCESS_SCREENSHOTS"):
        p.screenshot(path="docs/panel.png")

    def n(s):
        return p.locator(s).count()

    assert n("summary") == 20 and n(".pin") == 6 and n("img") == 0
    p.locator("#next").click()
    assert n("summary") == 14 and n("img") == 0
    p.locator("#prev").click()
    assert "app.example.org" in p.locator("details").first.text_content()
    p.evaluate("response={...response,recording:false,version:'p'}; panel.load()")
    p.get_by_text("Recording paused.", exact=False).wait_for(timeout=2000)
    p.evaluate("response={...response,recording:true,version:'r'}; panel.load()")
    p.locator("#event").select_option("new_session_created")
    assert n("summary") == 7
    p.locator("#event").select_option("new_source_ip")
    assert n("summary") == 9
    p.locator("#reset").click()
    p.locator(".pin").first.click()
    assert n("summary") == 6
    p.locator("#clear").click()
    p.locator("#search").fill("berlin")
    p.locator("#fit").click()
    assert "scale(16)" in p.locator(".land").get_attribute("style")
    p.locator("#reset").click()
    assert "scale(1)" in p.locator(".land").get_attribute("style")
    p.locator("summary").first.click()
    p.locator("#scope").select_option("local")
    assert n("summary") == 1 and n(".pin") == 0
    p.locator("#reset").click()
    p.locator("#search").fill("berlin")
    assert n("summary") == 6
    p.locator("#search").fill("")
    p.evaluate(
        """document.body.style.cssText='--primary-text-color:#e8f2fb;--primary-background-color:#0c1727;--card-background-color:#17273c;--divider-color:#28415c;--secondary-text-color:#adc6df;--primary-color:#65b8ff;color-scheme:dark'"""
    )
    for w in [390, 320, 530, 761, 920, 1440]:
        p.set_viewport_size({"width": w, "height": 900})
        p.wait_for_timeout(80)
        print(w, p.evaluate("panel.scrollWidth"), p.evaluate("panel.clientWidth"))
        assert p.evaluate("panel.scrollWidth<=panel.clientWidth")
        if w == 390 and os.getenv("IP_ACCESS_SCREENSHOTS"):
            p.screenshot(path="docs/mobile.png")
    p.evaluate(
        "response={...response,rows:[],map_enabled:false,healthy:false,version:'y'};panel.load()"
    )
    assert n("summary") == 0 and "off" in p.locator("#empty-map").inner_text()
    p.evaluate("panel.hass={...ha,user:{id:'two',is_admin:false}}")
    assert not p.locator("main").is_visible() and n("summary") == 0
    print("OK", errs)
    assert not errs
    b.close()
