# Bot Centurya Promoções — Bebês

Bot de promoções para Telegram, em Python, sem interface. Recriado no
molde do **Overnot Promoções** (grupo de hardware), adaptado para
produtos de bebê.

Ele busca ofertas com desconto nas lojas ativadas, filtra por regras,
monta o link de afiliado e publica no grupo do Telegram
**Centurya Promoções** (@CenturyaPromocoes), com foto, preço,
percentual de desconto e nome da loja. Evita republicar a mesma oferta
e roda sozinho, de hora em hora, pelo GitHub Actions — não precisa de
servidor próprio.

## Lojas

| Loja | Status | Motivo |
|---|---|---|
| Shopee | **Ativa** | Você já é afiliado |
| Amazon | Desativada | Ativar no futuro, quando você for afiliado |
| Mercado Livre | Desativada | Ativar no futuro |
| AliExpress | Desativada | Ativar no futuro (diferente do Overnot, onde está ativa) |
| Magalu | Desativada | Ativar no futuro |

Para ativar outra loja no futuro: implemente o buscador dela em
`bot.py` (hoje são placeholders, como KaBuM!/Pichau/Terabyte no
Overnot), coloque `enabled: true` no `config.json` e preencha o
`affiliate_id` dela.

## Regras (config.json)

- Categoria: bebês — `fralda, mamadeira, chupeta, carrinho de bebê,
  berço, cadeirinha, banheira bebê, lenço umedecido, leite infantil,
  roupa bebê`
- `min_discount: 20` (só posta com 20% off ou mais, igual ao Overnot)
- `max_price: 0` (sem teto)
- `max_posts_per_run: 3`
- `exclude`: termos de hardware (placa de vídeo, processador, RTX,
  SSD, etc.) e outros que não são de bebê, para não vazar oferta de
  hardware no grupo de bebês

## Arquivos

- `bot.py` — código principal (Shopee API GraphQL, feed CSV, envio
  para o Telegram, controle de já postados)
- `config.json` — grupo, regras e lojas
- `requirements.txt` — dependências (só `requests`)
- `posted.json` — IDs já postados, no formato do Overnot
  (`shopee:<id>`), para não repetir oferta
- `.github/workflows/bot.yml` — roda `bot.py` toda hora no GitHub
  Actions e salva o `posted.json` atualizado
- `post_deal.py` — ajudante para postar ofertas manualmente
  (ex.: ofertas achadas por busca)
- `.env.example` — exemplo de variáveis, sem valores reais
- `.gitignore` — impede subir o `.env` com o token para o GitHub

## Como funciona

1. `shopee_feed()` lê o feed CSV da Shopee (`SHOPEE_FEED_URL`),
   filtra por avaliação mínima 4,5, desconto mínimo e palavras de
   bebê no título, e ordena por maior desconto. O link de afiliado é
   montado via `shope.ee/an_redir` com o seu `SHOPEE_AFFILIATE_ID`.
2. Sem feed, `shopee_api()` consulta a API GraphQL de afiliados da
   Shopee (`productOfferV2`), com assinatura SHA256
   (`SHOPEE_APP_ID` + timestamp + corpo + `SHOPEE_SECRET`).
3. `passa()` aplica as regras (desconto mínimo, preço máximo,
   `include`/`exclude`).
4. `enviar()` monta a mensagem em HTML, tenta `sendPhoto` com a
   imagem e cai para `sendMessage` se falhar. Tem 3 tentativas e
   pausa quando o Telegram responde 429.
5. `main()` posta no máximo 3 ofertas por execução, com pausa de 3 s
   entre envios, para após 2 falhas no Telegram e salva os últimos
   2.000 IDs em `posted.json`.

## Configuração no GitHub (Secrets)

O bot já está pronto para o GitHub Actions. Não coloque token ou
senha no código. Crie o repositório, suba estes arquivos e cadastre
os Secrets em **Settings → Secrets and variables → Actions**:

| Secret | Para quê | Obrigatório |
|---|---|---|
| `TELEGRAM_TOKEN` | Token do bot @CenturyaPromocoesBot (BotFather) | Sim |
| `SHOPEE_AFFILIATE_ID` | Seu ID de afiliado Shopee (para o link do feed) | Sim, para o feed |
| `SHOPEE_APP_ID` | AppID da Shopee Open API | Para a API |
| `SHOPEE_SECRET` | Senha da Shopee Open API | Para a API |
| `SHOPEE_FEED_URL` | URL(s) do feed CSV da Shopee, separadas por vírgula | Não |
| `ALIEXPRESS_APP_KEY` | Chave da API de afiliados do AliExpress | Futuro |
| `ALIEXPRESS_APP_SECRET` | Segredo da API de afiliados do AliExpress | Futuro |
| `ALIEXPRESS_TRACKING_ID` | Tracking ID do AliExpress | Não |

Depois, ative o workflow na aba **Actions** do repositório. Ele roda
toda hora e também pode ser disparado manualmente
(`workflow_dispatch`).

> ⚠️ **Shopee Open API ainda não liberada:** hoje o painel de
> afiliados mostra AppID e Senha vazios — o acesso precisa ser
> pedido à Shopee. Enquanto isso, `shopee_api()` pula a loja sem
> quebrar o bot. O feed CSV (`SHOPEE_FEED_URL`) funciona sem a API.

## Rodar localmente

1. O bot e o grupo já existem: @CenturyaPromocoesBot já é admin do
   grupo @CenturyaPromocoes.
2. Copie `.env.example` para `.env` e preencha (o `.env` atual já
   tem `TELEGRAM_BOT_TOKEN` e `SHOPEE_AFFILIATE_ID` — não apague).
3. Instale as dependências: `pip install -r requirements.txt`
4. Teste sem postar: `DRY_RUN=1 python bot.py`
5. Rode de verdade: `python bot.py`

## Postar uma oferta manualmente

```bash
python post_deal.py deals.json
```

`deals.json` é uma lista com `title, price, old_price, discount,
url, image, store`. Posta no máximo 3, só com 20% off ou mais, e
atualiza o `posted.json`.
