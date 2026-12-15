# -*- coding: utf-8 -*-
import json
import os
import re
import html
from datetime import datetime
from xml.etree import ElementTree as ET

import requests

from color_normalizer import normalize_color, find_color_param, COLOR_PARAM_NAMES

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")
STATE_PATH = os.path.join(SCRIPT_DIR, "state.json")

HTML_TAG_RE = re.compile(r"<[^>]+>")
MULTI_SPACE_RE = re.compile(r"\s+")


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_state_for_prices(state_url=None):
    """Load state.json locally or from state_url, ensuring last_prices dict exists."""
    state = {}
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception as e:
            print(f"Warning: failed to read local state.json: {e}")
    elif state_url:
        try:
            resp = requests.get(state_url, timeout=30)
            if resp.ok:
                state = resp.json()
        except Exception as e:
            print(f"Warning: failed to fetch state_url ({state_url}): {e}")
    if not isinstance(state, dict):
        state = {}
    if not isinstance(state.get("last_prices"), dict):
        state["last_prices"] = {}
    return state


def save_state_compact(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))


def clean_html(text):
    if not text:
        return ""
    text = HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = MULTI_SPACE_RE.sub(" ", text)
    return text.strip()[:5000]


def calc_markup(cost, tiers, min_markup_uah):
    tier = next((t for t in tiers if t["min"] <= cost <= t["max"]), None)
    if tier is None:
        return None, False
    if not tier.get("available", True):
        fallback = next((t for t in tiers if t.get("available", True)), None)
        if fallback:
            price = round(cost * (1 + fallback["percent"] / 100.0) + fallback["fixed"])
            if price - cost < min_markup_uah:
                price = round(cost + min_markup_uah)
            return price, False
        return None, False
    percent = tier["percent"]
    fixed = tier["fixed"]
    price = round(cost * (1 + percent / 100.0) + fixed)
    if price - cost < min_markup_uah:
        price = round(cost + min_markup_uah)
    return price, True


def build_kasta_xml(config):
    cfg = config
    resp = requests.get(cfg["source_url"], timeout=300)
    source_bytes = resp.content
    root_in = ET.fromstring(source_bytes)
    offers_in = root_in.find("shop/offers")
    categories_in = root_in.find("shop/categories")

    yml = ET.Element("yml_catalog", {"date": datetime.now().strftime("%Y-%m-%d %H:%M")})
    shop = ET.SubElement(yml, "shop")

    currs = ET.SubElement(shop, "currencies")
    ET.SubElement(currs, "currency", {"id": "UAH", "rate": "1"})

    cats = ET.SubElement(shop, "categories")
    cat_ids = set()
    if categories_in is not None:
        for cat in categories_in.findall("category"):
            cid = cat.get("id")
            if cid and cid not in cat_ids:
                cat_ids.add(cid)
                new = ET.SubElement(cats, "category", {"id": cid})
                parent = cat.get("parentId")
                if parent:
                    new.set("parentId", parent)
                new.text = cat.text or ""

    offers = ET.SubElement(shop, "offers")
    markup_cfg = cfg["markup"]
    tiers = markup_cfg["tiers"]
    min_markup = markup_cfg["min_markup_uah"]
    old_mul = markup_cfg["old_price_multiplier"]
    promo_mul = markup_cfg["promo_price_multiplier"]
    stock_qty = markup_cfg.get("stock_quantity", 6)

    state = load_state_for_prices(cfg.get("state_url"))
    last_prices = state.get("last_prices", {})
    anomaly_cfg = cfg.get("anomaly_protection", {})
    anomaly_enabled = anomaly_cfg.get("enabled", True)
    max_drop_pct = float(anomaly_cfg.get("max_price_drop_percent", 50))
    min_ratio = 1.0 - (max_drop_pct / 100.0)

    new_last_prices = dict(last_prices)
    anomalies = []

    cnt = 0
    for offer in offers_in.findall("offer"):
        offer_id = offer.get("id")
        group_id = offer.get("group_id", "")
        price_src = float(offer.findtext("price", "0") or "0")
        src_available = offer.get("available", "true").strip().lower() != "false"

        final_price, available = calc_markup(price_src, tiers, min_markup)
        available = available and src_available

        prev_price = last_prices.get(offer_id)
        if (
            anomaly_enabled
            and prev_price is not None
            and prev_price > 0
            and price_src > 0
            and price_src < prev_price * min_ratio
        ):
            available = False
            anomalies.append({
                "id": offer_id,
                "name": (offer.findtext("name_ua") or offer.findtext("name") or "")[:80],
                "prev_price": prev_price,
                "new_price": price_src,
                "drop_pct": round((1 - price_src / prev_price) * 100, 1),
            })
        elif price_src > 0 and src_available:
            new_last_prices[offer_id] = round(price_src, 2)

        offer_attrs = {"id": offer_id, "available": "true" if available else "false"}
        if group_id:
            offer_attrs["group_id"] = group_id
        o = ET.SubElement(offers, "offer", offer_attrs)

        ET.SubElement(o, "currencyId").text = "UAH"
        ET.SubElement(o, "categoryId").text = offer.findtext("categoryId", "")

        if final_price is not None:
            final_price = round(final_price)
            ET.SubElement(o, "price").text = str(final_price)

            if available:
                old_price = round(final_price * old_mul)
                if old_price <= final_price:
                    old_price = final_price + 1
                ET.SubElement(o, "old_price").text = str(old_price)

                promo_price = round(final_price * promo_mul)
                ET.SubElement(o, "price_promo").text = str(promo_price)

                ET.SubElement(o, "stock_quantity").text = str(stock_qty)
        else:
            ET.SubElement(o, "price").text = "0"

        for pic in offer.findall("picture"):
            if pic.text:
                ET.SubElement(o, "picture").text = pic.text

        vendor = offer.findtext("vendor", "")
        if vendor:
            ET.SubElement(o, "vendor").text = vendor

        ET.SubElement(o, "article").text = offer.findtext("vendorCode", offer_id)

        name_ua = offer.findtext("name_ua", "")
        if name_ua:
            ET.SubElement(o, "name_ua").text = name_ua
        name_en = offer.findtext("name", "")
        if name_en:
            ET.SubElement(o, "name").text = name_en

        desc_ua = offer.findtext("description_ua", "")
        if desc_ua:
            ET.SubElement(o, "description_ua").text = clean_html(desc_ua)
        desc_en = offer.findtext("description", "")
        if desc_en:
            ET.SubElement(o, "description").text = clean_html(desc_en)

        barcode = offer.findtext("barcode", "")
        if barcode:
            ET.SubElement(o, "barcode").text = barcode

        color_found = False
        for param in offer.findall("param"):
            pname = param.get("name", "")
            if pname:
                pname_lower = pname.strip().lower()
                pvalue = param.text or ""
                if pname_lower in COLOR_PARAM_NAMES:
                    color_found = True
                    normalized = normalize_color(pvalue)
                    ET.SubElement(o, "param", {"name": "Колір"}).text = normalized
                else:
                    ET.SubElement(o, "param", {"name": pname}).text = pvalue

        if not color_found:
            ET.SubElement(o, "param", {"name": "Колір"}).text = "Комбінований"

        cnt += 1
        if cnt % 5000 == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Processed {cnt} offers...")

    state["last_prices"] = new_last_prices
    state["anomalies"] = anomalies[:200]
    state["anomalies_total"] = len(anomalies)
    save_state_compact(state)

    if anomalies:
        print(f"Anomaly protection disabled {len(anomalies)} offer(s) (drop > {max_drop_pct}%):")
        for item in anomalies[:10]:
            print(
                f"  - {item['id']} | {item['name']} | "
                f"{item['prev_price']} -> {item['new_price']} (-{item['drop_pct']}%)"
            )
    else:
        print("Anomaly protection: 0 price drop anomalies detected.")

    xml_decl = '<?xml version="1.0" encoding="UTF-8"?>\n'
    body = ET.tostring(yml, encoding="unicode")
    return xml_decl + body, cnt


def main():
    cfg = load_config()
    xml_str, total = build_kasta_xml(cfg)
    out_path = os.path.join(SCRIPT_DIR, cfg["output_file"])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(xml_str)
    print(f"Done. Total offers: {total}. Output: {out_path}")


if __name__ == "__main__":
    main()