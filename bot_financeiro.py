import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes, CommandHandler
import unicodedata
from datetime import datetime
import os
from dotenv import load_dotenv

load_dotenv()

# variáveis de ambiente
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
NOTION_TOKEN = os.getenv("NOTION_TOKEN")
DATABASE_ID = os.getenv("DATABASE_ID")
NOTION_VERSION = "2022-06-28"

if not TELEGRAM_TOKEN or not NOTION_TOKEN or not DATABASE_ID:
    raise ValueError("Variáveis de ambiente não configuradas.")

PAGAMENTOS_VALIDOS = {
    "debito",
    "credito",
    "pix",
    "salario",
    "bolsa",
}

TIPO_LABEL = {
    "entrada": "Entrada",
    "saida": "Saída",
}

PAGAMENTO_LABEL = {
    "debito": "Débito",
    "credito": "Crédito",
    "pix": "Pix",
    "salario": "Salário",
    "bolsa": "Bolsa",
}

def normalizar(texto: str) -> str:
    texto = texto.strip().lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return texto


def parse_message(text: str):
    if not text or not text.strip():
        raise ValueError(
            "Mensagem vazia.\n\nUse:\n25 saida pix almoço"
        )

    parts = text.strip().split()

    if len(parts) < 4:
        raise ValueError(
            "Formato inválido.\n\nUse:\nvalor tipo pagamento descricao\n\nExemplo:\n25 saida pix almoço"
        )

    # ===== VALOR =====
    valor_str = parts[0].replace(",", ".")
    try:
        valor = float(valor_str)
    except ValueError:
        raise ValueError("Valor inválido. Use número.\nEx: 25 saida pix almoço")

    if valor <= 0:
        raise ValueError("O valor deve ser maior que zero.")

    # ===== TIPO =====
    tipo_raw = normalizar(parts[1])

    if tipo_raw.startswith("e"):
        tipo = "entrada"
    elif tipo_raw.startswith("s"):
        tipo = "saida"
    else:
        raise ValueError("Tipo deve ser 'entrada' ou 'saida'.")

    # ===== PAGAMENTO =====
    pagamento = normalizar(parts[2])

    if pagamento not in PAGAMENTOS_VALIDOS:
        validos = ", ".join(sorted(PAGAMENTOS_VALIDOS))
        raise ValueError(
            f"Pagamento inválido.\nUse um destes: {validos}"
        )

    # ===== DESCRIÇÃO =====
    descricao = " ".join(parts[3:]).strip()

    if len(descricao) < 2:
        raise ValueError("Descrição muito curta.")

    return (
        valor,
        tipo,
        pagamento, 
        descricao.strip().capitalize(), 
)


def criar_pagina_notion(valor, tipo, pagamento, descricao):
    url = "https://api.notion.com/v1/pages"

    headers = {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Content-Type": "application/json",
        "Notion-Version": "2022-06-28",
    }

    data_iso = __import__("datetime").datetime.now().isoformat()

    tipo_formatado = TIPO_LABEL[tipo]
    pagamento_formatado = PAGAMENTO_LABEL[pagamento]

    payload = {
        "parent": {"database_id": DATABASE_ID},
        "properties": {
            "Descrição": {"title": [{"text": {"content": descricao}}]},
            "Data": {"date": {"start": data_iso}},
            "Valor": {"number": valor},
            "Tipo": {"select": {"name": tipo_formatado}},
            "Pagamento": {"select": {"name": pagamento_formatado}},
        },
    }

    r = requests.post(url, headers=headers, json=payload)
    r.raise_for_status()


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        text = update.message.text
        valor, tipo, pagamento, descricao = parse_message(text)

        criar_pagina_notion(valor, tipo, pagamento, descricao)

        await update.message.reply_text(
            f"✅ Lançado: {tipo} de R$ {valor} — {descricao}"
        )

    except Exception as e:
        await update.message.reply_text(f"❌ Erro: {e}")

# COMANDOS

def get_current_month_range():
    hoje = datetime.now()
    inicio = hoje.replace(day=1).strftime("%Y-%m-%d")
    fim = hoje.strftime("%Y-%m-%d")
    return inicio, fim

def formatar_data_notion(item):
    data_iso = item["properties"]["Data"]["date"]["start"]
    dt = datetime.fromisoformat(data_iso.replace("Z", ""))
    return dt.strftime("%d/%m")

def query_notion_by_type(tipo):
    inicio, fim = get_current_month_range()

    url = f"https://api.notion.com/v1/databases/{DATABASE_ID}/query"

    payload = {
        "sorts": [
        {
            "property": "Data",
            "direction": "descending"
        }
        ],
        "filter": {
            "and": [
                {
                    "property": "Tipo",
                    "select": {"equals": tipo}
                },
                {
                    "property": "Data",
                    "date": {
                        "on_or_after": inicio,
                        "on_or_before": fim
                    }
                }
            ]
        }
    }

    headers = {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json"
    }

    response = requests.post(url, json=payload, headers=headers)
    response.raise_for_status()
    return response.json()["results"]

async def saldo(update, context):
    try:
        entradas = query_notion_by_type("Entrada")
        saidas = query_notion_by_type("Saída")

        total_entradas = sum(
            item["properties"]["Valor"]["number"] or 0
            for item in entradas
        )

        total_saidas = sum(
            item["properties"]["Valor"]["number"] or 0
            for item in saidas
        )

        saldo_final = total_entradas - total_saidas

        mensagem = (
            f"📊 *Saldo do mês*\n\n"
            f"💰 Entradas: R$ {total_entradas:.2f}\n"
            f"💸 Saídas: R$ {total_saidas:.2f}\n"
            f"🧮 Saldo: R$ {saldo_final:.2f}"
        )

        await update.message.reply_text(mensagem, parse_mode="Markdown")

    except Exception as e:
        await update.message.reply_text(f"❌ Erro ao calcular saldo: {e}")

async def saidas(update, context):
    try:
        resultados = query_notion_by_type("Saída")

        if not resultados:
            await update.message.reply_text("Nenhuma saída neste mês 🎉")
            return

        linhas = ["💸 *Saídas do mês*\n"]

        for item in resultados:
            nome = item["properties"]["Descrição"]["title"][0]["plain_text"]
            valor = item["properties"]["Valor"]["number"]
            data_fmt = formatar_data_notion(item)

            linhas.append(f"• {data_fmt} — {nome} — R$ {valor:.2f}")

        await update.message.reply_text(
            "\n".join(linhas),
            parse_mode="Markdown"
        )

    except Exception as e:
        await update.message.reply_text(f"❌ Erro ao buscar saídas: {e}")

async def entradas(update, context):
    try:
        resultados = query_notion_by_type("Entrada")

        if not resultados:
            await update.message.reply_text("Nenhuma entrada neste mês 🙂")
            return

        linhas = ["💰 *Entradas do mês*\n"]

        for item in resultados:
            nome = item["properties"]["Descrição"]["title"][0]["plain_text"]
            valor = item["properties"]["Valor"]["number"]
            data_fmt = formatar_data_notion(item)

            linhas.append(f"• {data_fmt} — {nome} — R$ {valor:.2f}")

        await update.message.reply_text(
            "\n".join(linhas),
            parse_mode="Markdown"
        )

    except Exception as e:
        await update.message.reply_text(f"❌ Erro ao buscar entradas: {e}")


def main():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CommandHandler("saldo", saldo))
    app.add_handler(CommandHandler("saidas", saidas))
    app.add_handler(CommandHandler("entradas", entradas))
    app.run_polling()

if __name__ == "__main__":
    main()