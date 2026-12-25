import asyncio
import logging
import os
import tempfile
import time
from google import genai
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024

PROMPT = """
شاهد الفيديو واستمع إليه بعناية، ثم اكتب تعليقاً قصيراً ومشجعاً باللغة العربية يتضمن:
1. نقاط القوة: اذكر نقطتين إلى ثلاث نقاط قوة محددة وملموسة ظهرت فعلياً في الفيديو.
2. نقطة للتحسين: اذكر نقطة تحسين واحدة فقط عملية وبنّاءة إن وُجدت، وإذا كان الأداء ممتازاً اكتفِ بالثناء دون اختلاق ملاحظات.

التزم بالإيجاز والوضوح، واكتب النص بشكل نظيف بدون رموز تنسيق مثل النجوم أو الهاشتاج، ولا تذكر أي تفاصيل غير موجودة فعلياً في الفيديو.
""".strip()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

gemini_client = genai.Client(api_key=GEMINI_API_KEY)


def analyze_video_with_gemini(video_path: str) -> str:
    uploaded_file = gemini_client.files.upload(file=video_path)
    try:
        while getattr(uploaded_file.state, "name", str(uploaded_file.state)) == "PROCESSING":
            time.sleep(3)
            uploaded_file = gemini_client.files.get(name=uploaded_file.name)

        final_state = getattr(uploaded_file.state, "name", str(uploaded_file.state))
        if final_state != "ACTIVE":
            raise RuntimeError(f"فشلت معالجة الفيديو في Gemini: {final_state}")

        response = gemini_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[uploaded_file, PROMPT],
        )
        return (response.text or "").strip()
    finally:
        try:
            gemini_client.files.delete(name=uploaded_file.name)
        except Exception as cleanup_err:
            logger.warning("تعذر حذف الملف من Gemini: %s", cleanup_err)


async def handle_channel_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.video:
        return

    if not message.is_automatic_forward:
        return

    video = message.video
    if video.file_size and video.file_size > MAX_FILE_SIZE_BYTES:
        logger.warning("تجاوز الفيديو حد 20 ميجابايت، تم التخطي.")
        return

    temp_path = None
    try:
        tg_file = await context.bot.get_file(video.file_id)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            temp_path = tmp.name

        await tg_file.download_to_drive(custom_path=temp_path)
        logger.info("تم تنزيل الفيديو، جاري التحليل عبر Gemini...")

        feedback = await asyncio.to_thread(analyze_video_with_gemini, temp_path)

        if feedback:
            await message.reply_text(feedback)
            logger.info("تم نشر التعليق بنجاح.")

    except Exception as exc:
        logger.exception("حدث خطأ أثناء معالجة الفيديو: %s", exc)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


def main() -> None:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.VIDEO, handle_channel_video))

    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    port = int(os.environ.get("PORT", "10000"))

    if render_url:
        logger.info("تشغيل البوت بوضع Webhook على Render...")
        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path="webhook",
            webhook_url=f"{render_url}/webhook",
            allowed_updates=Update.ALL_TYPES,
        )
    else:
        logger.info("تشغيل البوت بوضع Polling...")
        app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
