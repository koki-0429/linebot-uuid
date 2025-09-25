# -*- coding: utf-8 -*-
import uuid
from flask import Flask, request, abort

from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import (
    MessageEvent, TextMessage, TextSendMessage,
    PostbackEvent, PostbackAction,
    TemplateSendMessage, ButtonsTemplate,
    StickerMessage
)

app = Flask(__name__)

# ===== 実験用：トークン直書き（公開環境では.env推奨） =====
LINE_CHANNEL_ACCESS_TOKEN = "7P7elBD153obgTKORbXpqM7eXsas8g6O6YH+voobY9g6KhpdSjU6VDIPVb/goHLLjnfjDUBIrcrN1INnPjA4BjJxm0LYUPJUfeGt7aI5zJPa45QmC/jW/dhgAb7yxNy1eUR4Gn/NG3FMnTJDnjQoPgdB04t89/1O/w1cDnyilFU="
LINE_CHANNEL_SECRET = "6b93c5cfcc89a32c0f5b7acb3bc5bec2"
# ===========================================================

line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)

# ユーザーごとの状態
# user_states[user_id] = {
#   "pending_id": str | None,      # 確認ボタンのUUID（一致したpostbackだけ通す）
#   "flow": ["name", "address", "phone"],
#   "index": 0..len(flow)-1,       # 現在の入力ターン
#   "values": {"name": None, "address": None, "phone": None},
#   "buffer": str | None,          # 確認待ちの入力値を一時保存
#   "prompted": bool               # 現在の項目でプロンプトを表示済みか
# }
user_states = {}

LABELS = {
    "name": "お名前を入力してください。",
    "address": "ご住所を入力してください。",
    "phone": "お電話番号を入力してください。"
}
CONFIRM_TEXT = {
    "name": "このお名前でよろしいですか？",
    "address": "このご住所でよろしいですか？",
    "phone": "このお電話番号でよろしいですか？"
}

def ensure_state(user_id):
    if user_id not in user_states:
        user_states[user_id] = {
            "pending_id": None,
            "flow": ["name", "address", "phone"],
            "index": 0,
            "values": {"name": None, "address": None, "phone": None},
            "buffer": None,
            "prompted": False,   # ← 初回だけプロンプトを出すためのフラグ
        }
    return user_states[user_id]

def prompt_next_input(reply_token, state):
    cur = state["flow"][state["index"]]
    state["prompted"] = True  # この項目の入力を促した印
    line_bot_api.reply_message(
        reply_token,
        TextSendMessage(text=LABELS[cur])
    )

@app.route("/callback", methods=['POST'])
def callback():
    signature = request.headers.get('X-Line-Signature', '')
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return 'OK'

@handler.add(MessageEvent, message=TextMessage)
def on_text(event):
    user_id = event.source.user_id
    text = event.message.text.strip()
    state = ensure_state(user_id)

    # 確認待ち（pending中）はテキストをブロック
    if state["pending_id"]:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="現在、確認中です。表示中の Yes/No から選択してください。")
        )
        return

    # 初回だけプロンプトを出す（すでに案内済みなら通さない）
    if (not state["prompted"]
        and all(v is None for v in state["values"].values())
        and state["index"] == 0):
        prompt_next_input(event.reply_token, state)
        return

    # 現在の項目の生テキストを受け付け、確認ボタンを出す
    cur = state["flow"][state["index"]]
    entered = text  # 必要ならここで形式チェック（電話番号のフォーマット等）

    state["buffer"] = entered
    pid = str(uuid.uuid4())
    state["pending_id"] = pid

    yes_data = f"pid={pid}&field={cur}&ans=yes"
    no_data  = f"pid={pid}&field={cur}&ans=no"

    confirm_msg = TemplateSendMessage(
        alt_text="入力の確認",
        template=ButtonsTemplate(
            text=f"{CONFIRM_TEXT[cur]}\n\n「{entered}」",
            actions=[
                PostbackAction(label="はい", data=yes_data),
                PostbackAction(label="いいえ", data=no_data),
            ]
        )
    )
    line_bot_api.reply_message(event.reply_token, confirm_msg)

@handler.add(MessageEvent, message=StickerMessage)
def on_sticker(event):
    user_id = event.source.user_id
    state = ensure_state(user_id)
    if state["pending_id"]:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="確認中はスタンプは無効です。Yes/Noを選択してください。")
        )
    else:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="スタンプは未対応です。テキストで入力してください。")
        )

@handler.add(PostbackEvent)
def on_postback(event):
    user_id = event.source.user_id
    state = ensure_state(user_id)

    # data をパース
    parsed = {}
    for item in event.postback.data.split("&"):
        if "=" in item:
            k, v = item.split("=", 1)
            parsed[k] = v

    pid   = parsed.get("pid")
    field = parsed.get("field")
    ans   = parsed.get("ans")

    # pending一致チェック（過去ボタン/別セッション無効化）
    if not state["pending_id"] or pid != state["pending_id"]:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="有効な操作ではありません。（過去のボタン、または別セッション）")
        )
        return

    # 期待している項目かを確認
    cur = state["flow"][state["index"]]
    if field != cur:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="現在確認していない項目への操作です。")
        )
        return

    # 確認結果で分岐
    if ans == "yes":
        # 確定して次へ
        state["values"][cur] = state["buffer"]
        state["buffer"] = None
        state["pending_id"] = None
        state["prompted"] = False  # 次の項目で再度プロンプトできるように戻す

        # 最終項目なら完了メッセージ
        if state["index"] == len(state["flow"]) - 1:
            name = state["values"]["name"]
            address = state["values"]["address"]
            phone = state["values"]["phone"]
            line_bot_api.reply_message(
                event.reply_token,
                TextSendMessage(text=f"登録が完了しました。\nお名前: {name}\nご住所: {address}\nお電話番号: {phone}")
            )
            # 次回のために初期化（必要に応じて保持するなら消さない）
            user_states[user_id] = {
                "pending_id": None,
                "flow": ["name", "address", "phone"],
                "index": 0,
                "values": {"name": None, "address": None, "phone": None},
                "buffer": None,
                "prompted": False,
            }
            return
        else:
            # 次の入力へ
            state["index"] += 1
            prompt_next_input(event.reply_token, state)
            return

    else:
        # もう一度同じ項目の入力を促す（buffer破棄）
        state["buffer"] = None
        state["pending_id"] = None
        state["prompted"] = False  # 再プロンプトを許可
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="申し訳ありません。もう一度入力してください。")
        )
        # 直後にプロンプトも流す
        prompt_next_input(event.reply_token, state)

if __name__ == "__main__":
    # ngrok なら 8000 → Webhook URL は https://xxxx.ngrok-free.app/callback
    app.run(host="0.0.0.0", port=8000, debug=True)
