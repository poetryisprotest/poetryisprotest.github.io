#!/usr/bin/env python3
"""Capture the public Bullock Cart Apps Script page as a static multi-tab HTML mirror."""
import argparse
import asyncio
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

DEFAULT_URL = "https://script.google.com/macros/s/AKfycbyU9zc3FzUMo0DofUks6N44VAUtgYp_53XYwV-Mpbej2dqD9l9Aqf_4sDAQCadbm4dB/exec"
EXPECTED_TABS = {"live", "archive", "policy", "about"}


def absolutize_css(css, stylesheet_url):
    pattern = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.I)
    def replace(match):
        raw = match.group(2).strip()
        if not raw or raw.startswith(("data:", "http:", "https:", "//", "#", "blob:")):
            return match.group(0)
        return 'url("' + urljoin(stylesheet_url, raw) + '")'
    return pattern.sub(replace, css)


async def find_dashboard_frame(page):
    end = asyncio.get_running_loop().time() + 75
    last_error = None
    while asyncio.get_running_loop().time() < end:
        for frame in page.frames:
            try:
                if await frame.locator(".portal-title").count():
                    await frame.locator(".nav-tab[data-tab]").first.wait_for(state="visible", timeout=5000)
                    return frame
            except Exception as exc:
                last_error = exc
        await page.wait_for_timeout(500)
    raise RuntimeError(f"Dashboard frame not found. Last browser error: {last_error}")


async def capture_tabs(frame):
    tabs = frame.locator(".nav-tab[data-tab]")
    panels = {}
    count = await tabs.count()
    if not count:
        raise RuntimeError("No dashboard navigation tabs were found.")
    for i in range(count):
        button = tabs.nth(i)
        tab = await button.get_attribute("data-tab")
        label = " ".join((await button.inner_text()).split())
        if not tab:
            continue
        await button.click(timeout=12000)
        panel = frame.locator(f"#view-{tab}.view-panel")
        try:
            await panel.wait_for(state="visible", timeout=12000)
        except PlaywrightTimeoutError:
            await frame.wait_for_timeout(1200)
        if await panel.count() == 0:
            raise RuntimeError(f"Tab '{label}' did not produce #view-{tab}.")
        text = await panel.first.inner_text()
        if len(text.strip()) < 20:
            raise RuntimeError(f"Tab '{label}' appears empty; refusing to publish.")
        panels[tab] = await panel.first.evaluate("(node) => node.outerHTML")
    missing = EXPECTED_TABS - set(panels)
    if missing:
        raise RuntimeError("Missing sections: " + ", ".join(sorted(missing)))
    return panels


async def read_styles(frame, context):
    rows = await frame.evaluate("""() => Array.from(document.styleSheets).map(s => {
      let css = null;
      try { css = Array.from(s.cssRules).map(r => r.cssText).join('\\n'); } catch(e) {}
      return {href: s.href || '', css};
    })""")
    styles = []
    for row in rows:
        href, css = row.get("href", ""), row.get("css")
        if not css and href.startswith(("http://", "https://")):
            try:
                response = await context.request.get(href, timeout=15000)
                if response.ok:
                    css = await response.text()
            except Exception:
                pass
        if css:
            styles.append((href, css))
    return styles


async def build(url):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 1440, "height": 1000})
        page = await context.new_page()
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if response and response.status >= 400:
                raise RuntimeError(f"Apps Script returned HTTP {response.status}.")
            frame = await find_dashboard_frame(page)
            await frame.locator(".event-info-card, .lineup-card").first.wait_for(state="attached", timeout=30000)
            await frame.wait_for_timeout(1000)

            source = await frame.content()
            base_url = frame.url
            panels = await capture_tabs(frame)
            styles = await read_styles(frame, context)

            soup = BeautifulSoup(source, "html.parser")
            container = soup.select_one(".container")
            nav = container.select_one(".nav-bar") if container else None
            if not container or not nav:
                raise RuntimeError("Could not find the dashboard container/navigation in captured HTML.")

            for node in container.select(".view-panel"):
                node.decompose()
            insertion = nav
            for tab in ("live", "archive", "policy", "about"):
                part = BeautifulSoup(panels[tab], "html.parser")
                node = part.select_one(".view-panel")
                if node is None:
                    raise RuntimeError(f"Captured section '{tab}' is malformed.")
                if tab == "live":
                    node.attrs.pop("hidden", None)
                else:
                    node["hidden"] = ""
                insertion.insert_after(node)
                insertion = node

            for tag in soup.find_all(src=True):
                tag["src"] = urljoin(base_url, tag["src"])
            for tag in soup.find_all(href=True):
                value = tag["href"]
                if value and not value.startswith(("#", "mailto:", "tel:", "javascript:", "data:", "http:", "https:", "//")):
                    tag["href"] = urljoin(base_url, value)
            for tag in soup.find_all("base"):
                tag.decompose()

            for link in list(soup.find_all("link", rel=lambda value: value and "stylesheet" in value)):
                href = urljoin(base_url, link.get("href", ""))
                css = next((text for sheet_url, text in styles if sheet_url == href or sheet_url == link.get("href")), None)
                if css:
                    style = soup.new_tag("style")
                    style.string = absolutize_css(css, href)
                    link.replace_with(style)
                else:
                    link["href"] = href

            # The mirror is static: remove any Apps Script-specific page scripts.
            for script in soup.find_all("script"):
                script.decompose()

            if soup.title:
                soup.title.string = "Bullock Cart Poetry | Live Lineup"
            else:
                title = soup.new_tag("title")
                title.string = "Bullock Cart Poetry | Live Lineup"
                soup.head.append(title)
            if not soup.head.find("meta", attrs={"charset": True}):
                soup.head.insert(0, soup.new_tag("meta", charset="utf-8"))
            if not soup.head.find("meta", attrs={"name": "viewport"}):
                soup.head.append(soup.new_tag("meta", attrs={"name": "viewport", "content": "width=device-width, initial-scale=1"}))

            js = soup.new_tag("script")
            js.string = """(() => {
              const buttons = [...document.querySelectorAll('.nav-tab[data-tab]')];
              const panels = [...document.querySelectorAll('.view-panel[id^="view-"]')];
              function show(tab) {
                panels.forEach(p => p.hidden = p.id !== 'view-' + tab);
                buttons.forEach(b => b.classList.toggle('is-active', b.dataset.tab === tab));
              }
              buttons.forEach(b => b.addEventListener('click', () => show(b.dataset.tab)));
              show('live');
            })();"""
            soup.body.append(js)

            stamp = soup.new_tag("p")
            stamp["class"] = ["mirror-refresh-stamp"]
            stamp.string = "Public mirror refreshed: " + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            footer = soup.select_one(".zine-footer")
            (footer.insert_after if footer else soup.body.append)(stamp)
            stamp_style = soup.new_tag("style")
            stamp_style.string = ".mirror-refresh-stamp{max-width:760px;margin:10px auto 0;text-align:center;font:11px/1.4 sans-serif;color:#625d50;opacity:.8}"
            soup.head.append(stamp_style)
            html = str(soup)
            if not re.match(r"\\s*<!doctype", html, re.I):
                html = "<!doctype html>\\n" + html
            return html
        finally:
            await context.close()
            await browser.close()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--out", default="bullockcart-live/index.html")
    args = parser.parse_args()
    html = await build(args.url)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    print(f"Created {target} ({len(html):,} characters).")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        print(f"Capture failed: {exc}", file=sys.stderr)
        raise
