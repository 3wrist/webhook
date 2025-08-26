from fastapi import FastAPI, Request, HTTPException
import aiohttp
import os
import discord
from dotenv import load_dotenv
from pyairtable import Table

load_dotenv()

AIRTABLE_API_KEY = os.getenv("AIRTABLE_API_KEY")
AIRTABLE_BASE_ID = os.getenv("AIRTABLE_BASE_ID")
AIRTABLE_TABLE_NAME = os.getenv("AIRTABLE_TABLE_NAME")

ROBLOSECURITY = os.getenv("ROBLOSECURITY")
ROBLOX_GAME_ID = os.getenv("ROBLOX_GAME_ID")
ROBLOX_IMAGE_ID = os.getenv("ROBLOX_IMAGE_ID")

# Inicializa Airtable
tabela = Table(AIRTABLE_API_KEY, AIRTABLE_BASE_ID, AIRTABLE_TABLE_NAME)

# FastAPI app rodando dentro do bot
discord_app = FastAPI()


async def criar_gamepass_real(usuario_roblox: str, nome: str, preco_robux: int):
    preco_total = round(preco_robux / 0.7)

    headers = {
        "Cookie": f".ROBLOSECURITY={ROBLOSECURITY}",
        "User-Agent": "Roblox/WinInet",
        "Content-Type": "application/json"
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        url_criar = "https://apis.roblox.com/game-passes/v1/game-passes"
        payload_criar = {
            "name": nome,
            "description": f"Entrega de {preco_robux} Robux para {usuario_roblox}",
            "universeId": int(ROBLOX_GAME_ID),
            "iconImageAssetId": int(ROBLOX_IMAGE_ID)
        }

        async with session.post(url_criar, json=payload_criar) as resp:
            if resp.status != 200:
                print(f"[ERRO] Criar Game Pass ({resp.status}): {await resp.text()}")
                return None
            data = await resp.json()
            gamepass_id = data["id"]
            print(f"[✓] Game Pass criado: ID={gamepass_id}")

        url_preco = f"https://economy.roblox.com/v1/game-passes/{gamepass_id}/product"
        payload_preco = {
            "priceInRobux": preco_total,
            "isForSale": True
        }

        async with session.patch(url_preco, json=payload_preco) as resp2:
            if resp2.status != 200:
                print(f"[ERRO] Preço Game Pass ({resp2.status}): {await resp2.text()}")
                return None

        return f"https://www.roblox.com/game-pass/{gamepass_id}/{nome.replace(' ', '-')}"


@discord_app.post("/webhook")
async def receber_webhook(request: Request):
    from main import bot, COR, IMAGEM_COMPRA_APROVADA

    try:
        body = await request.json()

        # Estrutura típica do webhook Pix do Bacen/EFI:
        pix = body.get("pix", [])
        if not pix:
            return {"message": "Nenhum Pix recebido."}

        pagamento = pix[0]
        txid = pagamento.get("txid")        # ID da cobrança
        valor = pagamento.get("valor")      # valor recebido
        chave = pagamento.get("chave")      # chave Pix usada
        end_to_end_id = pagamento.get("endToEndId")  # identificador único do Pix

        print(f"[✓] Pagamento recebido via Pix EFI: txid={txid}, valor={valor}, chave={chave}")

        # Busca no Airtable usando o txid como referência
        registros = tabela.search("PagamentoID", txid)
        for registro in registros:
            if registro.get("fields", {}).get("Status") == "Pendente":
                tabela.update(registro["id"], {"Status": "Pago"})

                campos = registro.get("fields")
                usuario_roblox = campos.get("UsuarioRoblox")
                usuario_discord_id = int(campos.get("UsuarioDiscordID"))
                quantidade = int(campos.get("Quantidade", 0))
                nome_gamepass = f"Robux - {quantidade}"

                link = await criar_gamepass_real(usuario_roblox, nome_gamepass, quantidade)
                if link:
                    tabela.update(registro["id"], {"LinkGamepass": link})

                    user = await bot.fetch_user(usuario_discord_id)
                    if user:
                        embed = discord.Embed(
                            title="✅ Pagamento Aprovado!",
                            description=(
                                f"Seu pagamento foi aprovado e seu Game Pass está pronto.\n"
                                f"Clique no link abaixo para comprá-lo e receber seus **{quantidade} Robux**!\n\n"
                                f"🔗 [Comprar Game Pass]({link})"
                            ),
                            color=COR
                        )
                        embed.set_image(url=IMAGEM_COMPRA_APROVADA)
                        await user.send(embed=embed)

                break

        return {"message": "Pagamento processado com sucesso."}

    except Exception as e:
        print("[Erro webhook]", e)
        raise HTTPException(status_code=500, detail=str(e))
