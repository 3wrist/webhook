# main_efi_full.py
"""
Versão limpa do main.py:
- Mantém todas as funcionalidades do bot (carrinho, UGC, criação de gamepass, tickets, música, Airtable, etc.)
- Remove integrações com Mercado Pago, Asaas, AlertPix e PayPal
- Mantém apenas o gateway Efi (Pix) como método de cobrança
"""
import os
import io
import uuid
import json
import base64
import asyncio
import threading
import datetime
import requests
import yt_dlp
import aiohttp

from dotenv import load_dotenv
from pyairtable import Api
import discord
from discord.ext import commands, tasks
from discord.ui import Button, View, Modal, TextInput, Select
from discord.utils import get

# ------------------ START WEBHOOK (FastAPI) ------------------ #
def iniciar_webhook_thread():
    # import local webhook app only when the thread starts (evita import circular)
    try:
        import uvicorn
        from webhook import discord_app
        uvicorn.run(discord_app, host="0.0.0.0", port=int(os.getenv("PORT", 3000)))
    except Exception as e:
        print("[Webhook] erro ao iniciar webhook:", e)

# Inicia o webhook em background (se houver webhook.py presente)
threading.Thread(target=iniciar_webhook_thread, daemon=True).start()

# ------------------ CONFIGURAÇÕES ------------------ #
load_dotenv()

PREF = "!"
bot = commands.Bot(command_prefix=PREF, intents=discord.Intents.all())

TOKEN = os.getenv("DISCORD_TOKEN")
ROBLOSECURITY = os.getenv("ROBLOSECURITY")  # necessário para criação de gamepass (se usar)
COR = 0xD3D3D3

# --- Efi Bank (PIX) ---
EFI_CLIENT_ID = os.getenv("EFI_CLIENT_ID")
EFI_CLIENT_SECRET = os.getenv("EFI_CLIENT_SECRET")
EFI_SANDBOX = os.getenv("EFI_SANDBOX", "true").lower() == "true"
PIX_CHAVE = os.getenv("EFI_PIX_KEY", "seuemail@dominio.com")

# --- Airtable ---
AIRTABLE_KEY = os.getenv("AIRTABLE_API_KEY")
AIRTABLE_BASE = os.getenv("AIRTABLE_BASE_ID")
AIRTABLE_TABLE = os.getenv("AIRTABLE_TABLE_NAME")
api = Api(AIRTABLE_KEY) if AIRTABLE_KEY else None
tabela = api.table(AIRTABLE_BASE, AIRTABLE_TABLE) if api and AIRTABLE_BASE and AIRTABLE_TABLE else None

# --- IDs / imagens / roles (substitua pelos seus IDs) ---
ID_CANAL_ADM = int(os.getenv("ID_CANAL_ADM", 1396284114486689812))
ID_CANAL_VIP = int(os.getenv("ID_CANAL_VIP", 1396285614680178701))
ID_CANAL_SUPORTE = int(os.getenv("ID_CANAL_SUPORTE", 1396285819085394092))
ID_CANAL_PAGAMENTO = int(os.getenv("ID_CANAL_PAGAMENTO", 1396285986274545808))

ID_CARGO_ADM = int(os.getenv("ID_CARGO_ADM", 1394088795086913619))
ID_CARGO_VIP = int(os.getenv("ID_CARGO_VIP", 1396287086239154206))
ID_CARGO_DONO = int(os.getenv("ID_CARGO_DONO", 1393996055724429423))

IMAGEM_CANAL_ADM = os.getenv("IMAGEM_CANAL_ADM", "https://exemplo.com/imagem-admin.png")
IMAGEM_CANAL_VIP = os.getenv("IMAGEM_CANAL_VIP", "https://exemplo.com/imagem-vip.png")
IMAGEM_CANAL_SUPORTE = os.getenv("IMAGEM_CANAL_SUPORTE", "https://raw.githubusercontent.com/HelberCruz/imagens-bot/main/WhatsApp%20Image%202025-08-02%20at%2021.59.45.jpeg")
IMAGEM_CANAL_COMPRA = os.getenv("IMAGEM_CANAL_COMPRA", "https://raw.githubusercontent.com/HelberCruz/imagens-bot/main/central%20de%20compras.png")
IMAGEM_PRECOS = os.getenv("IMAGEM_PRECOS", "https://raw.githubusercontent.com/HelberCruz/imagens-bot/main/precos.png")
IMAGEM_COMPRA_APROVADA = os.getenv("IMAGEM_COMPRA_APROVADA", "https://raw.githubusercontent.com/HelberCruz/imagens-bot/main/CompraAprovada.png")
IMAGEM_CANAL_PAGAMENTO = os.getenv("IMAGEM_CANAL_PAGAMENTO", "https://exemplo.com/imagem-pagamento.png")

# ROBLOX
ID_JOGO_ROBLOX = os.getenv("ID_ROBLOX_JOGO")
ID_USER_ROBLOX = os.getenv("ID_USER_ROBLOX", "7133635518")
TEXT_PASS = os.getenv("TEXTO_PADRAO", "Gamepass criado automaticamente")

# ------------------ CONTROLE ------------------ #
carrinhos = {}            # { user_id: [ProdutoUGC, ...] }
blacklist = []            # lista de ids banidos
pedidos_status = {}       # { user_id: {status: str, hora: datetime} }
vendas_dia = {"total": 0, "pagos": 0, "pendentes": 0}
usuarios_gastos = {}

# ------------------ HELPERS / CLASSES ------------------ #
class ProdutoUGC:
    def __init__(self, nome, preco, imagem, asset_id):
        self.nome = nome
        self.preco = preco
        self.imagem = imagem
        self.asset_id = asset_id

# Busca paginada dos UGCs do criador (Roblox catalog)
async def buscar_ugcs_do_criador(id_user_roblox: str, session: aiohttp.ClientSession):
    produtos = []
    cursor = ""
    while True:
        url = (
            f"https://catalog.roblox.com/v1/search/items?"
            f"category=3&creatorTargetId={id_user_roblox}&salesTypeFilter=1"
            f"&limit=30&sortOrder=Asc&cursor={cursor}"
        )
        async with session.get(url) as resp:
            if resp.status != 200:
                print("[UGC] erro ao buscar:", resp.status)
                break
            data = await resp.json()
            produtos.extend(data.get("data", []))
            cursor = data.get("nextPageCursor")
            if not cursor:
                break
    return produtos

# Registra pedido UGC no Airtable (cria e atualiza com PagamentoID)
async def registrar_pedido_airtable_ugc(interaction: discord.Interaction, produto: ProdutoUGC):
    if not tabela:
        print("[Airtable] não configurado")
        return None
    url_base = f"https://api.airtable.com/v0/{AIRTABLE_BASE}/{AIRTABLE_TABLE}"
    headers = {"Authorization": f"Bearer {AIRTABLE_KEY}", "Content-Type": "application/json"}
    pagamento_id = str(uuid.uuid4())
    payload_criar = {
        "records": [
            {
                "fields": {
                    "TipoPedido": "UGC",
                    "UsuarioDiscord": str(interaction.user),
                    "UsuarioRoblox": interaction.user.name,
                    "Quantidade": 1,
                    "total": float(produto.preco),
                    "Status": "Pendente",
                    "Data": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                }
            }
        ]
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url_base, json=payload_criar, headers=headers) as resp:
            resp_json = await resp.json()
            if resp.status not in (200, 201):
                print("[Airtable] erro criar:", resp.status, resp_json)
                return None
            record_id = resp_json['records'][0]['id']
        payload_update = {
            "records": [
                {"id": record_id, "fields": {"PagamentoID": pagamento_id}}
            ]
        }
        async with session.patch(url_base, json=payload_update, headers=headers) as resp2:
            if resp2.status not in (200, 201):
                print("[Airtable] erro update:", resp2.status, await resp2.text())
                return None
    print(f"[Airtable] Pedido UGC registrado: {record_id} / {pagamento_id}")
    return record_id, pagamento_id

# ------------------ ROBLOX HELPERS ------------------ #
async def obter_dados_roblox(nome: str):
    url = "https://users.roblox.com/v1/usernames/users"
    payload = {"usernames": [nome], "excludeBannedUsers": True}
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload) as resposta:
            if resposta.status != 200:
                return None
            dados = await resposta.json()
            if not dados["data"]:
                return None
            user_info = dados["data"][0]
            user_id = user_info["id"]
        avatar_url = f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={user_id}&size=420x420&format=Png&isCircular=true"
        async with aiohttp.ClientSession() as session:
            async with session.get(avatar_url) as avatar_res:
                avatar_json = await avatar_res.json()
                avatar_link = avatar_json["data"][0]["imageUrl"]
        return {
            "id": user_id,
            "nome": user_info["name"],
            "display": user_info.get("displayName", user_info["name"]),
            "avatar_url": avatar_link
        }

# Função para criar Gamepass (mantida, depende de ROBLOSECURITY)
async def criar_gamepass_roblox(user_id, nome_gamepass):
    url = "https://www.roblox.com/build/upload"
    headers = {"Cookie": f".ROBLOSECURITY={ROBLOSECURITY}", "User-Agent": "Roblox/WinInet"}
    data = {
        "name": nome_gamepass,
        "description": TEXT_PASS,
        "assetTypeId": 34,
        "groupId": "",
        "genreTypeId": 1,
        "gameId": int(ID_JOGO_ROBLOX) if ID_JOGO_ROBLOX else None
    }
    files = {'file': open('gamepass_icon.png', 'rb')} if os.path.exists('gamepass_icon.png') else {}
    async with aiohttp.ClientSession() as session:
        # Nota: esse endpoint é demonstrativo; Roblux pode exigir outras rotas/headers
        async with session.post(url, headers=headers, data=data) as resp:
            if resp.status == 200:
                print("✅ Gamepass criado")
                return True
            else:
                print("❌ Erro ao criar Gamepass:", resp.status, await resp.text())
                return False

# ------------------ EFI PIX (cobrança) ------------------ #
def criar_pagamento_pix(valor, descricao, email, nome):
    """
    Cria cobrança imediata no Efi (Pix). Retorna dict com payment_id, qr_code e qr_code_base64
    """
    base_url = "https://pix.api.efipay.com.br" if not EFI_SANDBOX else "https://pix-h.api.efipay.com.br"
    auth = (EFI_CLIENT_ID, EFI_CLIENT_SECRET)
    headers = {"Content-Type": "application/json"}
    payload = {
        "calendario": {"expiracao": 3600},
        "devedor": {"nome": nome, "cpf": "00000000000"},
        "valor": {"original": f"{valor:.2f}"},
        "chave": PIX_CHAVE,
        "solicitacaoPagador": descricao
    }
    try:
        response = requests.post(f"{base_url}/v2/cob", auth=auth, json=payload, headers=headers, timeout=15)
        if response.status_code in (200, 201):
            data = response.json()
            txid = data.get("txid")
            if data.get("loc") and data["loc"].get("id"):
                qr_response = requests.get(f"{base_url}/v2/loc/{data['loc']['id']}/qrcode", auth=auth, headers=headers, timeout=15)
                qr_data = qr_response.json()
                return {"payment_id": txid, "qr_code": qr_data.get("qrcode"), "qr_code_base64": qr_data.get("imagemQrcode")}
            else:
                # fallback: se sem loc, retorna txid
                return {"payment_id": txid, "qr_code": None, "qr_code_base64": None}
        else:
            print("[Efi] erro criar cobrança:", response.status_code, response.text)
            return None
    except Exception as e:
        print("[Efi] exceção ao criar cobrança:", e)
        return None

# ------------------ UI: Botões e Views ------------------ #
class ModalCompraRobux(discord.ui.Modal, title="💰 Painel de Compras – RBX"):
    def __init__(self, nome_roblox: str = ""):
        super().__init__()
        self.usuario_roblox = discord.ui.TextInput(label="Usuário no Roblox", placeholder="exemplo: kiev324", default=nome_roblox, required=True)
        self.quantidade_robux = discord.ui.TextInput(label="Quantidade de Robux", placeholder="100 até 10.000", required=True)
        self.add_item(self.usuario_roblox)
        self.add_item(self.quantidade_robux)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        nome_digitado = self.usuario_roblox.value
        try:
            quantidade_robux = int(self.quantidade_robux.value)
            if quantidade_robux < 100 or quantidade_robux > 10000:
                return await interaction.followup.send("❌ Quantidade inválida de Robux!", ephemeral=True)
        except ValueError:
            return await interaction.followup.send("❌ Digite apenas números válidos na quantidade de Robux.", ephemeral=True)

        dados = await obter_dados_roblox(nome_digitado)
        if not dados:
            return await interaction.followup.send("❌ Usuário inválido ou falha na conexão com a Roblox.", ephemeral=True)

        robux = quantidade_robux
        reais = robux * 0.048  # Exemplo de conversão (ajuste conforme sua tabela)
        embed = discord.Embed(title="🛒 Central de Vendas – RBX", description=f"Aqui estão as informações do usuário informado **{dados['nome']}**.\nConfirme abaixo.", color=COR)
        embed.set_thumbnail(url=dados["avatar_url"])
        embed.add_field(name="🪪 Nome de Exibição", value=dados["display"], inline=True)
        embed.add_field(name="🆔 Nome da Conta", value=dados["nome"], inline=True)
        embed.add_field(name="💸 Quantidade de Robux", value=str(robux), inline=True)
        embed.add_field(name="💵 Preço Total", value=f"R$ {reais:,.2f}", inline=True)
        embed.set_footer(text="RBX © 2025")
        view = ViewConfirmarCompra(usuario=dados, robux=robux, reais=reais)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

class ModalCompraUGC(discord.ui.Modal, title="🧢 Pedido de UGC"):
    def __init__(self, nome_roblox):
        super().__init__()
        self.add_item(discord.ui.TextInput(label="👤 Usuário no Roblox", placeholder="Ex: NomeDeUsuario", default=nome_roblox, required=True))
        self.add_item(discord.ui.TextInput(label="🔢 ID do Item", placeholder="Ex: 123456789", required=True))
        self.add_item(discord.ui.TextInput(label="📦 Quantidade", placeholder="Somente números inteiros", required=True))
        self.add_item(discord.ui.TextInput(label="🎨 Tipo de Item", placeholder="Ex: Chapéu, Camiseta, Cabelo...", required=True))

    async def on_submit(self, interaction: discord.Interaction):
        usuario_roblox = self.children[0].value.strip()
        item_id_input = self.children[1].value.strip()
        quantidade_input = self.children[2].value.strip()
        tipo = self.children[3].value.strip()
        if not item_id_input.isdigit():
            return await interaction.response.send_message("❌ O ID do item deve conter apenas números.", ephemeral=True)
        if not quantidade_input.isdigit() or int(quantidade_input) <= 0:
            return await interaction.response.send_message("❌ A quantidade deve ser um número inteiro positivo.", ephemeral=True)
        item_id = item_id_input
        quantidade = int(quantidade_input)
        thumbnail_url = f"https://www.roblox.com/asset-thumbnail/image?assetId={item_id}&width=420&height=420&format=png"
        embed = discord.Embed(title="✅ Pedido de UGC Recebido!", description=(f"👤 **Usuário Roblox**: `{usuario_roblox}`\n🧢 **ID do Item**: `{item_id}`\n🔢 **Quantidade**: `{quantidade}`\n🎨 **Tipo**: `{tipo}`"), color=COR)
        embed.set_image(url=thumbnail_url)
        await interaction.response.send_message(embed=embed, ephemeral=True)

class ButtonIniciarCompra(discord.ui.Button):
    def __init__(self, user: discord.User, tipo_compra: str, nome_roblox: str):
        super().__init__(label="Iniciar Compra", style=discord.ButtonStyle.success)
        self.user = user
        self.tipo_compra = tipo_compra
        self.nome_roblox = nome_roblox

    async def callback(self, interaction: discord.Interaction):
        if interaction.user != self.user:
            await interaction.response.send_message("Apenas o comprador pode iniciar essa compra.", ephemeral=True)
            return
        if self.tipo_compra == "comprar_robux":
            await interaction.response.send_modal(ModalCompraRobux(self.nome_roblox))
        elif self.tipo_compra == "comprar_ugc":
            await interaction.response.send_modal(ModalCompraUGC(self.nome_roblox))

class ButtonCancelarCompra(discord.ui.Button):
    def __init__(self, canal: discord.TextChannel, categoria: discord.CategoryChannel, user: discord.User):
        super().__init__(label="Cancelar Compra", style=discord.ButtonStyle.danger)
        self.canal = canal
        self.categoria = categoria
        self.user = user

    async def callback(self, interaction: discord.Interaction):
        if interaction.user != self.user:
            await interaction.response.send_message("Você não tem permissão para usar este botão.", ephemeral=True)
            return
        overwrite = self.categoria.overwrites_for(self.user)
        overwrite.view_channel = False
        await self.categoria.set_permissions(self.user, overwrite=overwrite)
        await interaction.response.send_message("❌ Compra cancelada. O canal será fechado.", ephemeral=True)
        await self.canal.delete(reason="Compra cancelada pelo usuário.")

class ViewCompra(discord.ui.View):
    def __init__(self, canal, categoria, user, tipo_compra, nome_roblox):
        super().__init__(timeout=180)
        self.canal = canal
        self.categoria = categoria
        self.user = user
        self.tipo_compra = tipo_compra
        self.nome_roblox = nome_roblox
        self.add_item(ButtonIniciarCompra(user=user, tipo_compra=tipo_compra, nome_roblox=nome_roblox))
        self.add_item(ButtonCancelarCompra(canal, categoria, user))

class ViewConfirmarCompra(discord.ui.View):
    def __init__(self, usuario, robux, reais):
        super().__init__(timeout=300)
        self.usuario = usuario
        self.robux = robux
        self.reais = reais

    @discord.ui.button(label="✅ Confirmar", style=discord.ButtonStyle.green)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        descricao = f"Compra de {self.robux} Robux para {self.usuario['nome']}"
        nome_cliente = interaction.user.name
        email_cliente = f"{interaction.user.id}@discord.com"
        pagamento = criar_pagamento_pix(self.reais, descricao, email_cliente, nome_cliente)
        if not pagamento:
            return await interaction.followup.send("❌ Erro ao gerar o pagamento Pix. Tente novamente mais tarde.", ephemeral=True)
        # Registrar no Airtable (se configurado)
        if tabela:
            try:
                registro = {
                    "TipoPedido": "Robux",
                    "UsuarioDiscord": str(interaction.user),
                    "UsuarioRoblox": self.usuario["nome"],
                    "UsuarioDiscordID": str(interaction.user.id),
                    "Quantidade": self.robux,
                    "total": round(self.reais, 2),
                    "Status": "Pendente",
                    "Data": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "PagamentoID": str(pagamento.get("payment_id"))
                }
                tabela.create(registro)
            except Exception as e:
                print("[Airtable] erro ao criar registro:", e)
                await interaction.followup.send("⚠️ Pagamento gerado, mas houve erro ao registrar no banco de dados.", ephemeral=True)
        # Envia embed com QR para o usuário
        embed_pagamento = discord.Embed(title="💳 Pagamento via Pix", description=(f"👤 **Usuário Roblox:** `{self.usuario['nome']}`\n🪙 **Robux:** `{self.robux}`\n💰 **Total:** R$ {self.reais:,.2f}\n\n📎 **Chave Pix (copie e cole):**\n```{pagamento.get('qr_code')}```"), color=COR)
        embed_pagamento.set_footer(text="Pagamento válido por 30 minutos.")
        qr_base64 = pagamento.get("qr_code_base64")
        if qr_base64:
            try:
                qr_bytes = base64.b64decode(qr_base64)
                qr_file = discord.File(io.BytesIO(qr_bytes), filename="pix.png")
                embed_pagamento.set_image(url="attachment://pix.png")
                await interaction.followup.send(embed=embed_pagamento, file=qr_file, ephemeral=True)
            except Exception as e:
                print("[Efi] falha ao montar qr:", e)
                await interaction.followup.send(embed=embed_pagamento, ephemeral=True)
        else:
            await interaction.followup.send(embed=embed_pagamento, ephemeral=True)
        await interaction.followup.send("⌛ Aguardando confirmação do pagamento... Assim que for aprovado, seu pedido será processado.", ephemeral=True)

    @discord.ui.button(label="✏️ Editar Informações", style=discord.ButtonStyle.secondary)
    async def editar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ModalCompraRobux())

    @discord.ui.button(label="❌ Cancelar Compra", style=discord.ButtonStyle.danger)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔴 Compra cancelada!", ephemeral=True)

# Botão individual para cada produto UGC com registro no Airtable
class BotaoProduto(Button):
    def __init__(self, produto: ProdutoUGC, usuario: discord.User):
        super().__init__(label=f"Adicionar: {produto.nome}", style=discord.ButtonStyle.primary, custom_id=f"add_{usuario.id}_{produto.asset_id}")
        self.produto = produto
        self.usuario = usuario
    async def callback(self, interaction: discord.Interaction):
        if self.usuario.id in blacklist:
            return await interaction.response.send_message("❌ Você está na blacklist e não pode fazer compras.", ephemeral=True)
        carrinho = carrinhos.setdefault(self.usuario.id, [])
        for item in carrinho:
            if item.asset_id == self.produto.asset_id:
                return await interaction.response.send_message("❗ Este item já está no seu carrinho.", ephemeral=True)
        carrinho.append(self.produto)
        await registrar_pedido_airtable_ugc(interaction, self.produto)
        await interaction.response.send_message(f"✅ `{self.produto.nome}` foi adicionado ao seu carrinho.", ephemeral=True)

class ViewCarrinhoUGC(View):
    def __init__(self, usuario: discord.User, produtos: list):
        super().__init__(timeout=None)
        self.usuario = usuario
        self.produtos = produtos
        for produto in produtos:
            self.add_item(BotaoProduto(produto, usuario))
        if carrinhos.get(usuario.id):
            self.add_item(Button(label="🛒 Ver Carrinho", style=discord.ButtonStyle.success, custom_id=f"carrinho_{usuario.id}"))

# ------------------ COMANDOS ------------------ #
@bot.command(name="catalogo")
async def catalogo(ctx):
    await ctx.defer()
    if ctx.author.id in blacklist:
        return await ctx.send("❌ Você está na blacklist.", ephemeral=True)
    view_init = View()
    view_init.add_item(Button(label="🛒 Ver Carrinho", style=discord.ButtonStyle.success, custom_id=f"carrinho_{ctx.author.id}"))
    await ctx.send("🛍️ Veja os produtos abaixo:", view=view_init)
    async with aiohttp.ClientSession() as session:
        ugcs = await buscar_ugcs_do_criador(ID_USER_ROBLOX, session)
    produtos_catalogo = []
    for item in ugcs:
        nome = item.get("name")
        preco = item.get("price", {}).get("amount", 0)
        imagem = item.get("thumbnailUrl")
        asset_id = item.get("id")
        produto = ProdutoUGC(nome, preco, imagem, asset_id)
        produtos_catalogo.append(produto)
    # Mostra os primeiros 6 produtos com botões (exemplo)
    for produto in produtos_catalogo[:6]:
        embed = discord.Embed(title=produto.nome, description=f"Preço: {produto.preco} Robux", color=COR)
        embed.set_thumbnail(url=produto.imagem)
        view = View()
        view.add_item(BotaoProduto(produto, ctx.author))
        await ctx.send(embed=embed, view=view)

@bot.command(name="comprar")
async def cmd_comprar(ctx):
    embed = discord.Embed(title="Comprar Robux ou UGC", description="Compre Robux e UGC de Forma Rápida e Fácil!", color=COR)
    embed.set_image(url=IMAGEM_CANAL_COMPRA)
    view = View()
    view.add_item(Select(placeholder="Escolha o que deseja comprar", options=[
        discord.SelectOption(label="Comprar UGC", description="Adquira itens UGC exclusivos", value="comprar_ugc"),
        discord.SelectOption(label="Comprar Robux", description="Compre Robux facilmente", value="comprar_robux")
    ], custom_id="select_comprar"))
    await ctx.send(embed=embed, view=view)

@bot.command()
async def pagar(ctx):
    if ctx.author.id not in carrinhos or not carrinhos[ctx.author.id]:
        return await ctx.send("🛒 Seu carrinho está vazio.")
    total = sum(p.preco for p in carrinhos[ctx.author.id])
    msg = f"Para pagar **R${total}**, você pode usar Pix:\n\n🔢 Chave Pix: `{PIX_CHAVE}`\n\nDepois clique no botão abaixo para enviar o comprovante."
    embed = discord.Embed(title="💸 Pagamento via Pix", description=msg, color=COR)
    embed.set_image(url=IMAGEM_CANAL_PAGAMENTO)
    view = View()
    view.add_item(Button(label="Confirmar Pagamento", style=discord.ButtonStyle.success, custom_id=f"confirma_{ctx.author.id}"))
    await ctx.send(embed=embed, view=view)

# Musica - usando yt_dlp (básico)
ytdl_format_options = {'format': 'bestaudio/best', 'noplaylist': True, 'quiet': True, 'extract_flat': 'in_playlist'}
ffmpeg_options = {'options': '-vn'}
ytdl = yt_dlp.YoutubeDL(ytdl_format_options)

class YTDLSource(discord.PCMVolumeTransformer):
    def __init__(self, source, *, data, volume=0.5):
        super().__init__(source, volume)
        self.data = data
        self.title = data.get('title')
        self.url = data.get('url')

    @classmethod
    async def from_url(cls, url, *, loop=None, stream=False):
        loop = loop or asyncio.get_event_loop()
        data = await loop.run_in_executor(None, lambda: ytdl.extract_info(url, download=not stream))
        if 'entries' in data:
            data = data['entries'][0]
        filename = data['url'] if stream else ytdl.prepare_filename(data)
        return cls(discord.FFmpegPCMAudio(filename, **ffmpeg_options), data=data)

@bot.command()
async def play(ctx, url: str):
    if not ctx.author.voice:
        return await ctx.send("Você precisa estar em um canal de voz para usar este comando.")
    channel = ctx.author.voice.channel
    voice_client = get(bot.voice_clients, guild=ctx.guild)
    if not voice_client:
        voice_client = await channel.connect()
    player = await YTDLSource.from_url(url, loop=bot.loop, stream=True)
    voice_client.play(player)
    await ctx.send(f"Tocando: {player.title}")

@bot.command()
async def pular(ctx):
    voice_client = get(bot.voice_clients, guild=ctx.guild)
    if voice_client and voice_client.is_playing():
        voice_client.stop()
        await ctx.send("Música pulada.")
    else:
        await ctx.send("Nenhuma música tocando.")

@bot.command()
async def parar(ctx):
    voice_client = get(bot.voice_clients, guild=ctx.guild)
    if voice_client:
        await voice_client.disconnect()
        await ctx.send("Desconectado do canal de voz.")
    else:
        await ctx.send("Não estou conectado a nenhum canal de voz.")

# ------------------ ON_MESSAGE automações ------------------ #
@bot.event
async def on_message(message):
    if message.author.bot:
        return
    content = message.content.lower()
    respostas = {
        "forma de pagamento": "Atualmente aceitamos **Pix**. Você pode gerar o pagamento usando o comando `!pagar`.",
        "quanto tempo demora": "O prazo padrão de entrega é **11 minutos** após a confirmação do pagamento.",
        "como funciona": "Você escolhe o produto no catálogo, adiciona ao carrinho, e finaliza pelo botão `!pagar`.",
        "reembolso": "Reembolsos são analisados manualmente. Se você pagou duplicado, abra um ticket."
    }
    for palavra, resposta in respostas.items():
        if palavra in content:
            await message.channel.send(f"🔎 {resposta}")
            break
    await bot.process_commands(message)

# ------------------ Select / Tickets / Suporte ------------------ #
class SelectMotivo(Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Problema com Robux", value="robux"),
            discord.SelectOption(label="Problema com UGC", value="ugc"),
            discord.SelectOption(label="Problema com Membro", value="membro")
        ]
        super().__init__(placeholder="Escolha o motivo do atendimento", options=options, custom_id="motivo_suporte")
    async def callback(self, interaction: discord.Interaction):
        categoria = self.values[0]
        nome = f"🎫・ticket-{interaction.user.name}".replace(" ", "-").lower()
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            interaction.guild.get_role(ID_CARGO_ADM): discord.PermissionOverwrite(view_channel=True, send_messages=True)
        }
        canal = await interaction.guild.create_text_channel(nome, overwrites=overwrites)
        await canal.send(f"{interaction.user.mention} abriu um ticket sobre **{categoria}**.")
        await interaction.response.send_message("✅ Ticket criado com sucesso!", ephemeral=True)

@bot.command()
async def suporte(ctx):
    embed = discord.Embed(title=" Suporte - RBX", description="Clique abaixo para abrir um ticket com base no seu problema.", color=COR)
    embed.set_image(url=IMAGEM_CANAL_SUPORTE)
    view = View()
    view.add_item(SelectMotivo())
    await ctx.send(embed=embed, view=view)

class ButtonFecharTicket(discord.ui.View):
    def __init__(self, autor_id):
        super().__init__(timeout=None)
        self.autor_id = autor_id

    @discord.ui.button(label="❌ Fechar Ticket", style=discord.ButtonStyle.danger, custom_id="fechar_ticket")
    async def fechar(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = interaction.user
        if user.id != self.autor_id and not user.guild_permissions.manage_channels:
            await interaction.response.send_message("⚠️ Apenas o criador do ticket ou um administrador pode fechá-lo.", ephemeral=True)
            return
        canal_original = interaction.channel
        await interaction.response.defer(ephemeral=True)
        mensagens = []
        async for m in canal_original.history(limit=100, oldest_first=True):
            mensagens.append(f"{m.author.name}: {m.content}")
        log_texto = "\n".join(mensagens) or "Nenhuma mensagem no ticket."
        nome_categoria = "📁 Tickets Arquivados"
        categoria_arquivamento = discord.utils.get(interaction.guild.categories, name=nome_categoria)
        if not categoria_arquivamento:
            categoria_arquivamento = await interaction.guild.create_category(nome_categoria, overwrites={interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False), interaction.guild.get_role(ID_CARGO_ADM): discord.PermissionOverwrite(view_channel=True)})
        canal_arquivo = await interaction.guild.create_text_channel(name=f"🗂️・{canal_original.name}", category=categoria_arquivamento)
        await canal_arquivo.send(content=f"📄 Log do ticket `{canal_original.name}` fechado por {user.mention}:", file=discord.File(fp=io.StringIO(log_texto), filename="log_ticket.txt"))
        await interaction.followup.send("✅ Ticket fechado e arquivado com sucesso!", ephemeral=True)
        await canal_original.delete()

# ------------------ Handler unificado de interações ------------------ #
produtos_catalogo = []  # cache temporário
@bot.event
async def on_interaction(interaction: discord.Interaction):
    data = interaction.data or {}
    custom_id = data.get("custom_id")
    if not custom_id:
        return
    user = interaction.user
    # Adicionar produto ao carrinho (custom_id: add_{userId}_{assetId})
    if custom_id.startswith("add_"):
        _, user_id, asset_id = custom_id.split("_", 2)
        if str(user.id) != user_id:
            return await interaction.response.send_message("⚠️ Este botão não é seu.", ephemeral=True)
        produto = next((p for p in produtos_catalogo if str(p.asset_id) == str(asset_id)), None)
        if produto:
            carrinhos.setdefault(user.id, []).append(produto)
            return await interaction.response.send_message(f"✅ {produto.nome} adicionado ao carrinho.", ephemeral=True)
    # Ver carrinho
    if custom_id.startswith("carrinho_"):
        uid = int(custom_id.split("_",1)[1])
        if uid != user.id:
            return await interaction.response.send_message("❌ Este carrinho não pertence a você.", ephemeral=True)
        produtos = carrinhos.get(user.id, [])
        if not produtos:
            return await interaction.response.send_message("🛒 Seu carrinho está vazio.", ephemeral=True)
        msg = "🛒 **Seu carrinho contém:**\n\n"
        for p in produtos:
            link = f"https://www.roblox.com/catalog/{p.asset_id}"
            msg += f"• **{p.nome}** — `{p.preco} Robux` → <{link}>\n"
        view = View()
        view.add_item(Button(label="✅ Finalizar Pedido", style=discord.ButtonStyle.success, custom_id=f"finalizar_{user.id}"))
        return await interaction.response.send_message(msg, view=view, ephemeral=True)
    # Finalizar compra (custom_id: finalizar_{userId})
    if custom_id.startswith("finalizar_"):
        parts = custom_id.split("_")
        if len(parts) == 2:
            _, uid = parts
            if str(user.id) != uid:
                return await interaction.response.send_message("⚠️ Este botão não é seu.", ephemeral=True)
        produtos = carrinhos.get(user.id, [])
        if not produtos:
            return await interaction.response.send_message("🛒 Seu carrinho está vazio.", ephemeral=True)
        total = sum(p.preco for p in produtos)
        nomes = ", ".join(p.nome for p in produtos)
        embed = discord.Embed(title="🧾 Pedido - Finalização", description=f"Produtos: {nomes}\nTotal: R${total}", color=COR)
        return await interaction.response.send_message(embed=embed, ephemeral=True)
    # Voltar (simula abrir catálogo)
    if custom_id.startswith("voltar_"):
        try:
            await interaction.response.defer()
        except:
            pass
        return
    # Esvaziar carrinho
    if custom_id.startswith("esvaziar_"):
        carrinhos[user.id] = []
        return await interaction.response.send_message("🧹 Seu carrinho foi esvaziado.", ephemeral=True)
    # Confirma pagamento (usado pelo comando pagar)
    if custom_id.startswith("confirma_"):
        uid = int(custom_id.split("_",1)[1])
        if uid != user.id:
            return await interaction.response.send_message("❌ Este botão não é seu.", ephemeral=True)
        # Marca pedido como 'Aguardando confirmação' (exemplo)
        pedidos_status[user.id] = {"status": "Aguardando confirmação", "hora": datetime.datetime.utcnow()}
        return await interaction.response.send_message("✅ Confirmação recebida. Envie o comprovante para a staff.", ephemeral=True)
    # Fechar ticket
    if custom_id == "fechar_ticket":
        view = ButtonFecharTicket(user.id)
        return await view.fechar(interaction, None)

# ------------------ ESTATÍSTICAS / TAREFAS ------------------ #
@tasks.loop(hours=24)
async def resumo_diario():
    canal = bot.get_channel(ID_CANAL_ADM)
    hoje_str = datetime.datetime.now().strftime("%d/%m/%Y")
    try:
        registros = tabela.all() if tabela else []
        total = pagos = pendentes = 0
        for registro in registros:
            fields = registro.get("fields", {})
            data_pedido = fields.get("Data", "")
            status = str(fields.get("Status","")).lower()
            if hoje_str in data_pedido:
                total += 1
                if status == "pago":
                    pagos += 1
                elif status.lower() in ("pendente", "pendentes"):
                    pendentes += 1
        if canal:
            embed = discord.Embed(title="📊 Resumo diário - The Drop", description=(f" **Data:** {hoje_str}\n\n **Total de pedidos:** `{total}`\n **Pedidos pagos:** `{pagos}`\n **Pedidos pendentes:** `{pendentes}`"), color=COR)
            embed.set_image(url=IMAGEM_CANAL_ADM)
            await canal.send(embed=embed)
    except Exception as e:
        print("[Resumo Diário] erro:", e)
        if canal:
            await canal.send("⚠️ Ocorreu um erro ao gerar o resumo diário.")

# ------------------ OUTROS COMANDOS ADMIN ------------------ #
@bot.command()
@commands.has_role(ID_CARGO_ADM)
async def aprovar_reembolso(ctx, user: discord.Member, pedido_id: int):
    await ctx.send(f"✅ Reembolso do pedido {pedido_id} para {user.mention} aprovado.")

@bot.command()
@commands.has_role(ID_CARGO_ADM)
async def negar_reembolso(ctx, user: discord.Member, pedido_id: int):
    await ctx.send(f"❌ Reembolso do pedido {pedido_id} para {user.mention} negado.")

@bot.command()
async def adicionar_blacklist(ctx, user: discord.Member):
    if ctx.author.guild_permissions.administrator:
        if user.id not in blacklist:
            blacklist.append(user.id)
            await ctx.send(f"Usuário {user.mention} adicionado à blacklist.")
        else:
            await ctx.send("Usuário já está na blacklist.")
    else:
        await ctx.send("Você não tem permissão para isso.")

@bot.command()
async def remover_blacklist(ctx, user: discord.Member):
    if ctx.author.guild_permissions.administrator:
        if user.id in blacklist:
            blacklist.remove(user.id)
            await ctx.send(f"Usuário {user.mention} removido da blacklist.")
        else:
            await ctx.send("Usuário não está na blacklist.")
    else:
        await ctx.send("Você não tem permissão para isso.")

@bot.command()
async def meus_gastos(ctx):
    gasto = usuarios_gastos.get(ctx.author.id, 0)
    await ctx.send(f"Você já gastou R${gasto} na The Drop.")

@bot.command()
async def statuspedido(ctx):
    status_info = pedidos_status.get(ctx.author.id)
    if not status_info:
        return await ctx.send("❌ Você não possui pedidos ativos.")
    status = status_info["status"]
    hora = status_info["hora"].strftime("%d/%m %H:%M")
    embed = discord.Embed(title="📦 Status do seu pedido", description=f"Status atual: **{status}**\nRegistrado em: {hora}", color=COR)
    await ctx.send(embed=embed)

@bot.command()
async def meuspedidos(ctx):
    embed = discord.Embed(title="📜 Seus pedidos anteriores", description="Aqui vão seus pedidos antigos (exemplo):\n- Pedido #1020 em 10/07\n- Pedido #1015 em 05/07", color=COR)
    await ctx.send(embed=embed)

# ------------------ STARTUP ------------------ #
@bot.event
async def on_ready():
    try:
        resumo_diario.start()
    except Exception:
        pass
    print(f"🟢 Bot pronto (versão limpo – Efi PIX ativo)")

if __name__ == "__main__":
    bot.run(TOKEN)
