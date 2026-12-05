"""
Bot Centurya Promoções - Bebês
Bot de promoções para Telegram, em Python, sem interface.
Recriado no molde do Overnot Promoções (hardware), adaptado para bebês.

Busca ofertas com desconto nas lojas ativadas, filtra por regras,
monta o link de afiliado e publica no grupo @CenturyaPromocoes,
com foto, preço, percentual de desconto e nome da loja.
Evita republicar a mesma oferta e roda sozinho, de hora em hora,
pelo GitHub Actions — não precisa de servidor próprio.

Lojas: só a Shopee ativa no início. Amazon, Mercado Livre, AliExpress
e Magalu ficam desativadas no config.json, prontas para ativar no
futuro, quando o usuário virar afiliado em cada uma.

Credenciais: nunca ficam no código. Localmente, lê o arquivo .env
da mesma pasta. No GitHub Actions, lê os Secrets do repositório.
O bot aceita TELEGRAM_BOT_TOKEN (nome usado no .env local) ou
TELEGRAM_TOKEN (nome do Secret no GitHub, igual ao Overnot).

Atenção: o acesso à Shopee Open API ainda não foi liberado para a
conta do usuário (AppID e Senha vazios no painel de afiliados).
Por isso shopee_api() pula a loja sem quebrar quando faltam as
credenciais, e o feed CSV (SHOPEE_FEED_URL) é opcional.
"""
import csv
import hashlib
import io
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

import requests

BASE = Path(__file__).parent

# --- .env local (stdlib, sem depender de python-dotenv) -------------------
# No GitHub Actions as variáveis já vêm dos Secrets; localmente, o .env
# é a fonte. Valores existentes nunca são sobrescritos.


def _load_dotenv():
    env_file = BASE / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()

with open(BASE / "config.json", encoding="utf-8") as f:
    CONFIG = json.load(f)

CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", CONFIG.get("telegram_chat_id", "@CenturyaPromocoes"))
# Nome do .env local tem prioridade; Secret do GitHub como fallback.
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "") or os.getenv("TELEGRAM_TOKEN", "")
POSTED_FILE = BASE / "posted.json"
QUEUE_FILE = BASE / "deals_queue.json"
DRY_RUN = os.getenv("DRY_RUN", "") == "1"


def load_queue():
    if not QUEUE_FILE.exists():
        return []
    try:
        data = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_queue(queue):
    QUEUE_FILE.write_text(json.dumps(queue, ensure_ascii=False, indent=2), encoding="utf-8")


def load_posted():
    if POSTED_FILE.exists():
        try:
            data = json.loads(POSTED_FILE.read_text(encoding="utf-8"))
            return set(data) if isinstance(data, list) else set()
        except (json.JSONDecodeError, OSError):
            return set()
    return set()


def save_posted(posted):
    # Igual ao Overnot: guarda só os últimos 2.000 IDs postados.
    POSTED_FILE.write_text(
        json.dumps(sorted(posted)[-2000:], ensure_ascii=False), encoding="utf-8"
    )


def _norm(text):
    return (text or "").lower()


def passa(p):
    """Aplica as regras do config.json a uma oferta."""
    rules = CONFIG.get("rules", {})
    if p.get("discount", 0) < rules.get("min_discount", 20):
        return False
    max_price = rules.get("max_price", 0) or 0
    if max_price and p.get("price", 0) > max_price:
        return False
    title = _norm(p.get("title", ""))
    include = rules.get("include") or []
    if include and not any(_norm(k) in title for k in include):
        return False
    exclude = rules.get("exclude") or []
    if any(_norm(k) in title for k in exclude):
        return False
    return True


def link(p, store):
    """Aplica o affiliate_template da loja, se houver."""
    template = (store or {}).get("affiliate_template", "") or ""
    url = p.get("url", "")
    if not template:
        return url
    aff_id = os.getenv("SHOPEE_AFFILIATE_ID", "")
    return (
        template.replace("{url_encoded}", urllib.parse.quote(url, safe=""))
        .replace("{url}", url)
        .replace("{affiliate_id}", aff_id)
    )


def _shopee_affiliate_url(url):
    """Link de afiliado Shopee via redirect shope.ee (usado pelo feed)."""
    aff_id = os.getenv("SHOPEE_AFFILIATE_ID", "")
    if not aff_id:
        return url
    return (
        "https://shope.ee/an_redir?origin_link="
        + urllib.parse.quote(url, safe="")
        + f"&affiliate_id={aff_id}&sub_id=telegram"
    )


def _discount(price, original):
    if not original or original <= 0 or price >= original:
        return 0
    return round((1 - price / original) * 100)


def _product_id(store_key, raw_id, url=""):
    """ID no formato do Overnot, ex.: shopee:20499032842."""
    if raw_id:
        return f"{store_key}:{raw_id}"
    # Fallback: último número da URL da Shopee (...-i.<shop_id>.<item_id>)
    if url:
        tail = url.rstrip("/").split("-i.")[-1].split(".")
        if tail:
            return f"{store_key}:{tail[-1]}"
    return f"{store_key}:{url}"


# --- Shopee: API GraphQL de afiliados --------------------------------------


def shopee_api(store):
    """Consulta a API GraphQL de afiliados da Shopee.

    Sem SHOPEE_APP_ID / SHOPEE_SECRET, pula a loja sem quebrar
    (é o caso atual: o acesso à Open API ainda não foi liberado).
    """
    app_id = os.getenv("SHOPEE_APP_ID", "")
    secret = os.getenv("SHOPEE_SECRET", "")
    if not app_id or not secret:
        print("Shopee API: sem credenciais (SHOPEE_APP_ID/SHOPEE_SECRET), pulando.")
        return []
    keywords = store.get("keywords") or store.get("title_keywords") or []
    if not keywords:
        keywords = ["fralda"]
    offers = []
    for keyword in keywords:
        payload = json.dumps(
            {
                "query": (
                    "query { productOfferV2(listType: 0, sortType: 2, "
                    f'keyword: "{keyword}", pageSize: 30) {{ nodes {{ '
                    "productId productName price originalPrice imageUrl "
                    "offerLink ratingStar }} }} }"
                )
            }
        )
        timestamp = str(int(time.time()))
        signature = hashlib.sha256(
            f"{app_id}{timestamp}{payload}{secret}".encode("utf-8")
        ).hexdigest()
        try:
            r = requests.post(
                "https://open-api.affiliate.shopee.com.br/graphql",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"SHA256 Credential={app_id}, Timestamp={timestamp}, Signature={signature}",
                },
                timeout=30,
            )
            r.raise_for_status()
            nodes = r.json().get("data", {}).get("productOfferV2", {}).get("nodes", [])
        except Exception as e:  # noqa: BLE001 - API pode falhar, não pode quebrar o bot
            print(f"Shopee API: erro ao consultar '{keyword}': {e}")
            continue
        for n in nodes:
            price = float(n.get("price") or 0)
            original = float(n.get("originalPrice") or 0)
            offers.append(
                {
                    "id": _product_id("shopee", n.get("productId"), n.get("offerLink", "")),
                    "title": n.get("productName", ""),
                    "price": price,
                    "original_price": original,
                    "discount": _discount(price, original),
                    "url": n.get("offerLink", ""),
                    "image": n.get("imageUrl", ""),
                    "rating": float(n.get("ratingStar") or 0),
                }
            )
    return offers


# --- Shopee: feed CSV (alternativa, preferencial quando há URL) -------------


def _feed_rows(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        text = resp.read().decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(text)))


def _col(row, *names):
    for key, value in row.items():
        kl = (key or "").lower()
        if any(n in kl for n in names):
            return value or ""
    return ""


def shopee_feed(store):
    """Lê um ou mais feeds CSV da Shopee (SHOPEE_FEED_URL, separados por vírgula).

    Sem a URL, retorna vazio sem quebrar. Filtra por avaliação mínima,
    desconto mínimo e palavras no título, e ordena por maior desconto.
    """
    feed_url = os.getenv("SHOPEE_FEED_URL", "")
    if not feed_url:
        print("Shopee feed: sem URL (SHOPEE_FEED_URL), pulando.")
        return []
    print(f"Shopee feed: URL presente ({len(feed_url)} caracteres), baixando...")
    min_rating = store.get("min_rating", 4.5)
    title_keywords = [k.lower() for k in (store.get("title_keywords") or [])]
    offers = []
    for url in [u.strip() for u in feed_url.split(",") if u.strip()]:
        try:
            rows = _feed_rows(url)
            print(f"Shopee feed: {len(rows)} linhas lidas.")
        except Exception as e:  # noqa: BLE001
            print(f"Shopee feed: erro ao ler {url}: {e}")
            continue
        for row in rows:
            # Formato real do feed Shopee BR (10.000 linhas, 2026-12-04):
            # image_link,itemid,price,global_category1,description,
            # global_category2,global_item_attributes,item_rating,sale_price,
            # global_catid2,discount_percentage,image_link_3,title,global_catid1,
            # product_link,product_short link
            # price = preço original, sale_price = preço com desconto,
            # discount_percentage = % de desconto. Não há coluna
            # original_price, então usar as colunas exatas, não _col()
            # genérico (que pegava image_link como link e zerava o desconto).
            title = (row.get("title") or _col(row, "product", "name", "title") or "").strip()
            if title_keywords and not any(k in title.lower() for k in title_keywords):
                continue
            try:
                original = float(str(row.get("price") or _col(row, "price")).replace("R$", "").replace(",", ".").strip() or 0)
                price = float(str(row.get("sale_price") or original).replace("R$", "").replace(",", ".").strip() or original)
                rating = float(str(row.get("item_rating") or _col(row, "rating", "star")).replace(",", ".").strip() or 0)
                try:
                    discount = int(float(row.get("discount_percentage") or 0))
                except ValueError:
                    discount = 0
                if not discount:
                    discount = _discount(price, original)
            except ValueError:
                continue
            if rating and rating < min_rating:
                continue
            product_url = row.get("product_link") or _col(row, "product_link", "link", "url")
            offers.append(
                {
                    "id": _product_id("shopee", row.get("itemid") or _col(row, "product_id", "item_id"), product_url),
                    "title": title,
                    "price": price,
                    "original_price": original,
                    "discount": discount,
                    "url": product_url,
                    "image": row.get("image_link") or _col(row, "image"),
                    "rating": rating,
                }
            )
    offers.sort(key=lambda p: p.get("discount", 0), reverse=True)
    print(f"Shopee feed: {len(offers)} ofertas após filtro de título/avaliação.")
    return offers


def shopee(store):
    """Shopee: tenta o feed primeiro; sem feed, tenta a API."""
    offers = shopee_feed(store)
    if offers:
        return offers
    return shopee_api(store)


# --- Outras lojas: placeholders (igual a KaBuM!/Pichau/Terabyte no Overnot) ---


def pendente(nome):
    print(f"{nome}: integração ainda não adicionada, pulando.")
    return []


ADAPTERS = {
    "shopee": shopee,
    "amazon": lambda store: pendente("Amazon"),
    "mercado_livre": lambda store: pendente("Mercado Livre"),
    "aliexpress": lambda store: pendente("AliExpress"),
    "magalu": lambda store: pendente("Magalu"),
}


# --- Envio para o Telegram ---------------------------------------------------


def enviar(p, url):
    """Monta a mensagem em HTML e posta no grupo. 3 tentativas, pausa em 429."""
    if DRY_RUN:
        print("[DRY_RUN] postaria:", p["title"][:80], f"- {p['discount']}% OFF - {url}")
        return True
    if not BOT_TOKEN:
        print("Sem token do Telegram (TELEGRAM_BOT_TOKEN/TELEGRAM_TOKEN), não foi possível enviar.")
        return False
    title = p["title"][:150]
    store_name = p.get("store_name", "Shopee")
    text = (
        f"🍼 <b>{title}</b>\n\n"
        f"💰 R$ {p['price']:.2f}  (-{p['discount']}%)\n"
        f"🏷️ De R$ {p['original_price']:.2f} por R$ {p['price']:.2f}\n"
        f"🏬 {store_name}\n\n"
        f"🛒 <a href=\"{url}\">Comprar com desconto</a>\n\n"
        f"#promocao #bebe #CenturyaPromocoes"
    )
    for attempt in range(3):
        try:
            if p.get("image"):
                api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
                payload = {"chat_id": CHAT_ID, "photo": p["image"], "caption": text, "parse_mode": "HTML"}
            else:
                api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
                payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}
            r = requests.post(api_url, data=payload, timeout=30)
            if r.status_code == 429:
                wait = int(r.json().get("parameters", {}).get("retry_after", 30))
                print(f"Telegram 429, aguardando {wait}s...")
                time.sleep(wait)
                continue
            if r.ok:
                return True
            print(f"Telegram erro {r.status_code}: {r.text[:200]}")
            # Foto pode falhar; tenta só com texto na próxima tentativa.
            p["image"] = ""
        except Exception as e:  # noqa: BLE001
            print(f"Telegram erro na tentativa {attempt + 1}: {e}")
        time.sleep(3)
    return False


# --- Execução -----------------------------------------------------------------


def main():
    posted = load_posted()
    rules = CONFIG.get("rules", {})
    max_posts = rules.get("max_posts_per_run", 3)
    count = 0
    failures = 0
    # Fila de ofertas já verificadas (preço conferido na página): a
    # automação posta daqui primeiro, antes de tentar feed/API.
    queue = load_queue()
    remaining = []
    shopee_store = CONFIG.get("stores", {}).get("shopee", {})
    for p in queue:
        if count >= max_posts:
            remaining.append(p)
            continue
        if p.get("id") in posted or p.get("url") in posted:
            continue
        if not passa(p):
            continue
        p["store_name"] = shopee_store.get("name", "Shopee")
        url = link(p, shopee_store)
        if enviar(p, url):
            posted.add(p["id"])
            if p.get("url"):
                posted.add(p["url"])
            count += 1
            print(f"postado (fila): {p['title'][:80]} - {p['discount']}% OFF")
            if count < max_posts:
                time.sleep(3)
        else:
            failures += 1
            remaining.append(p)
            if failures >= 2:
                print("2 falhas no Telegram, parando.")
                break
    save_queue(remaining)
    if count >= max_posts or failures >= 2:
        save_posted(posted)
        print(f"{count} promoções postadas")
        return
    for store_key, store in CONFIG.get("stores", {}).items():
        if not store.get("enabled"):
            print(f"{store.get('name', store_key)}: desativada, pulando.")
            continue
        adapter = ADAPTERS.get(store_key)
        if not adapter:
            print(f"{store.get('name', store_key)}: sem buscador, pulando.")
            continue
        try:
            offers = adapter(store)
        except Exception as e:  # noqa: BLE001 - uma loja não pode derrubar as outras
            print(f"{store_key}: erro ao buscar ofertas: {e}")
            continue
        for p in offers:
            if p.get("id") in posted or p.get("url") in posted:
                continue
            if not passa(p):
                continue
            p["store_name"] = store.get("name", store_key)
            url = link(p, store)
            if enviar(p, url):
                posted.add(p["id"])
                if p.get("url"):
                    posted.add(p["url"])
                count += 1
                print(f"postado: {p['title'][:80]} - {p['discount']}% OFF")
                if count >= max_posts:
                    break
                time.sleep(3)
            else:
                failures += 1
                if failures >= 2:
                    print("2 falhas no Telegram, parando.")
                    break
        if count >= max_posts or failures >= 2:
            break
    save_posted(posted)
    print(f"{count} promoções postadas")


if __name__ == "__main__":
    main()
