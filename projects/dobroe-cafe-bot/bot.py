from telegram import Update, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, ConversationHandler
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import os
from datetime import datetime
import gspread
from reports import normalize, read_users, record, read_reports
import logging
import asyncio

# Настройки и данные находятся вне каталога с исходниками.
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
DATA = os.environ["CAFE_DATA_DIR"]
staff_df = read_users(os.path.join(DATA, "sotrudniki.xlsx"))
admin_df = read_users(os.path.join(DATA, "admins.xlsx"))
ALLOWED_USERS_FILE = os.path.join(DATA, "allowed_users.txt")
report_file_path = os.path.join(DATA, "sotrudniki_otchety.xlsx")
SEND_MESSAGE, SEND_YASLI, SEND_SAD, CHANGE_YASLI, CHANGE_SAD = range(5)
admin_chat_map = {}
user_phone_map = {}
sheet = None
if os.getenv("CAFE_SHEET_ID"):
    client = gspread.service_account(filename=os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
    sheet = client.open_by_key(os.environ["CAFE_SHEET_ID"]).sheet1


def add_allowed_user(chat_id: int):
    """Добавляет chat_id в список разрешенных пользователей."""
    if not os.path.exists(ALLOWED_USERS_FILE):
        with open(ALLOWED_USERS_FILE, "w") as f:
            pass
    with open(ALLOWED_USERS_FILE, "r") as f:
        allowed_ids = f.read().splitlines()
    if str(chat_id) not in allowed_ids:
        with open(ALLOWED_USERS_FILE, "a") as f:
            f.write(str(chat_id) + "\n")

def get_allowed_users():
    """Возвращает список разрешенных chat_id."""
    if not os.path.exists(ALLOWED_USERS_FILE):
        return []
    with open(ALLOWED_USERS_FILE, "r") as f:
        return [int(line.strip()) for line in f.readlines() if line.strip().isdigit()]

async def save_sotrudnik_report(phone_number, yasli_count, sad_count, context, is_update=False):
    """Excel хранит актуальные значения, Google Sheets — дополнительный журнал."""
    staff = staff_df[staff_df["phone_number"] == phone_number]
    if staff.empty:
        return False, "Пользователь не найден"
    try:
        row = record(report_file_path, staff.iloc[0], yasli_count, sad_count, update=is_update)
    except ValueError as exc:
        return False, str(exc) if str(exc).startswith(("Отчёт", "Нет отчёта", "Введите")) else "Проверьте справочник."
    except Exception:
        return False, "Не удалось записать отчёт."
    if sheet is not None:
        try:
            # В журнал передаются только агрегированные показатели по учреждению.
            values = [row[k] for k in ("date", "time", "kindergarten_number", "yasli_count", "sad_count")]
            await asyncio.to_thread(sheet.append_row, values + ["update" if is_update else "new"])
        except Exception:
            await notify_admin(context, "Отчёт сохранён локально, но не попал в журнал Google Sheets.")
    return True, "update" if is_update else "new"


async def notify_admin(context: ContextTypes.DEFAULT_TYPE, message: str):
    """Отправляет уведомление администраторам об ошибке."""
    for phone, chat_id in admin_chat_map.items():
        try:
            await context.bot.send_message(chat_id=chat_id, text=f"Ошибка: {message}")
        except Exception:
            logging.warning("Не удалось завершить операцию")

# === Хэндлеры ===
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    contact_button = KeyboardButton("Поделиться контактом", request_contact=True)
    markup = ReplyKeyboardMarkup([[contact_button]], resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text("Пожалуйста, поделитесь своим контактом для входа.", reply_markup=markup)

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отменяет текущий диалог."""
    await update.message.reply_text("Диалог отменен.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END

async def handle_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_contact = update.message.contact
    if user_contact.user_id != update.effective_user.id:
        await update.message.reply_text("Отправьте свой контакт через кнопку /start.")
        return
    try:
        normalized_phone = normalize(user_contact.phone_number)
    except ValueError:
        await update.message.reply_text("Проверьте номер.")
        return
    chat_id = update.message.chat_id

    admin_row = admin_df[admin_df["phone_number"] == normalized_phone]
    if not admin_row.empty:
        full_name = f'{admin_row.iloc[0]["last_name"]} {admin_row.iloc[0]["first_name"]} {admin_row.iloc[0]["middle_name"]}'
        add_allowed_user(chat_id)
        admin_chat_map[normalized_phone] = chat_id
        user_phone_map[chat_id] = normalized_phone
        markup = ReplyKeyboardMarkup([["/send_to_everyone"], ["/export_report"]], resize_keyboard=True)
        await update.message.reply_text(f"Добро пожаловать в Админ-панель, {full_name} 👑", reply_markup=markup)
        return

    staff_row = staff_df[staff_df["phone_number"] == normalized_phone]
    if not staff_row.empty:
        full_name = f'{staff_row.iloc[0]["last_name"]} {staff_row.iloc[0]["first_name"]} {staff_row.iloc[0]["middle_name"]}'
        add_allowed_user(chat_id)
        user_phone_map[chat_id] = normalized_phone
        markup = ReplyKeyboardMarkup([["/send_info"], ["/change_info"], ["/cancel"]], resize_keyboard=True)
        await update.message.reply_text(f"Добро пожаловать, {full_name}, рады что ты в нашей команде! 🎉", reply_markup=markup)
        return

    await update.message.reply_text("Извините, ваш номер не найден в базе. Доступ запрещён.", reply_markup=ReplyKeyboardRemove())

async def send_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    if chat_id not in get_allowed_users() or chat_id not in user_phone_map:
        await update.message.reply_text("Доступ запрещён.")
        return ConversationHandler.END
    await update.message.reply_text("Сколько будет детей в ЯСЛЯХ? (Введите целое число или используйте /cancel для отмены)")
    return SEND_YASLI

async def change_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    if chat_id not in get_allowed_users() or chat_id not in user_phone_map:
        await update.message.reply_text("Доступ запрещён.")
        return ConversationHandler.END
    phone = user_phone_map.get(chat_id)
    if os.path.exists(report_file_path):
        try:
            df = read_reports(report_file_path)
            if df.empty or df[(df["phone_number"] == phone) & (df["date"] == str(datetime.now().date()))].empty:
                await update.message.reply_text("Вы еще не отправляли данные за сегодня. Используйте /send_info.")
                return ConversationHandler.END
        except Exception:
            logging.warning("Не удалось завершить операцию")
            await update.message.reply_text("Ошибка при проверке данных. Попробуйте позже.")
            return ConversationHandler.END
    else:
        await update.message.reply_text("Вы еще не отправляли данные за сегодня. Используйте /send_info.")
        return ConversationHandler.END
    await update.message.reply_text("Введите новое количество детей в ЯСЛЯХ: (Введите целое число или используйте /cancel для отмены)")
    return CHANGE_YASLI

async def handle_yasli_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        yasli = int(text)
        if yasli < 0 or yasli > 1000:
            await update.message.reply_text("Пожалуйста, введите число от 0 до 1000.")
            return SEND_YASLI
        context.user_data["yasli"] = yasli
        await update.message.reply_text("Сколько будет детей в САДАХ? (Введите целое число или используйте /cancel для отмены)")
        return SEND_SAD
    except ValueError:
        await update.message.reply_text("Пожалуйста, введите целое число или используйте /cancel для отмены.")
        return SEND_YASLI

async def handle_sad_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        sad = int(text)
        if sad < 0 or sad > 1000:
            await update.message.reply_text("Пожалуйста, введите число от 0 до 1000.")
            return SEND_SAD
        sad_count = sad
        yasli_count = context.user_data.get("yasli")
        if yasli_count is None:
            await update.message.reply_text("Ошибка: данные о яслях не найдены. Пожалуйста, начните заново с /send_info.")
            return ConversationHandler.END
        chat_id = update.message.chat_id
        phone = user_phone_map.get(chat_id)

        if not phone:
            await update.message.reply_text("Не удалось определить пользователя.")
            return ConversationHandler.END

        success, result = await save_sotrudnik_report(phone, yasli_count, sad_count, context)
        if success:
            await update.message.reply_text("Спасибо! Данные сохранены! 🎉", reply_markup=ReplyKeyboardMarkup([["/send_info"], ["/change_info"], ["/cancel"]], resize_keyboard=True))
        else:
            await update.message.reply_text(f"Ошибка: {result}")
        return ConversationHandler.END
    except ValueError:
        await update.message.reply_text("Пожалуйста, введите целое число или используйте /cancel для отмены.")
        return SEND_SAD

async def handle_change_yasli_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        yasli = int(text)
        if yasli < 0 or yasli > 1000:
            await update.message.reply_text("Пожалуйста, введите число от 0 до 1000.")
            return CHANGE_YASLI
        context.user_data["yasli"] = yasli
        await update.message.reply_text("Введите новое количество детей в САДАХ: (Введите целое число или используйте /cancel для отмены)")
        return CHANGE_SAD
    except ValueError:
        await update.message.reply_text("Пожалуйста, введите целое число или используйте /cancel для отмены.")
        return CHANGE_YASLI

async def handle_change_sad_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        sad = int(text)
        if sad < 0 or sad > 1000:
            await update.message.reply_text("Пожалуйста, введите число от 0 до 1000.")
            return CHANGE_SAD
        sad_count = sad
        yasli_count = context.user_data.get("yasli")
        if yasli_count is None:
            await update.message.reply_text("Ошибка: данные о яслях не найдены. Пожалуйста, начните заново с /change_info.")
            return ConversationHandler.END
        chat_id = update.message.chat_id
        phone = user_phone_map.get(chat_id)

        if not phone:
            await update.message.reply_text("Не удалось определить пользователя.")
            return ConversationHandler.END

        success, result = await save_sotrudnik_report(phone, yasli_count, sad_count, context, is_update=True)
        if success:
            await update.message.reply_text("Данные успешно обновлены! 🎉", reply_markup=ReplyKeyboardMarkup([["/send_info"], ["/change_info"], ["/cancel"]], resize_keyboard=True))
        else:
            await update.message.reply_text(f"Ошибка: {result}")
        return ConversationHandler.END
    except ValueError:
        await update.message.reply_text("Пожалуйста, введите целое число или используйте /cancel для отмены.")
        return CHANGE_SAD

async def send_to_everyone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = user_phone_map.get(update.message.chat_id)
    if phone in admin_df["phone_number"].tolist():
        await update.message.reply_text("Введите сообщение для рассылки:")
        return SEND_MESSAGE
    await update.message.reply_text("Доступ запрещён.")
    return ConversationHandler.END

async def handle_broadcast_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if user_phone_map.get(update.message.chat_id) not in admin_df["phone_number"].tolist():
        return ConversationHandler.END
    text = update.message.text
    user_ids = list(user_phone_map)
    for uid in user_ids:
        try:
            await context.bot.send_message(chat_id=uid, text=text)
            await asyncio.sleep(0.1)
        except Exception:
            logging.warning("Не удалось завершить операцию")
    await update.message.reply_text("Рассылка завершена.")
    return ConversationHandler.END

async def export_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = user_phone_map.get(update.message.chat_id)
    if phone in admin_df["phone_number"].tolist():
        try:
            with open(report_file_path, "rb") as stream:
                await context.bot.send_document(chat_id=update.message.chat_id, document=stream)
            await update.message.reply_text("Отчет отправлен.")
        except Exception:
            logging.warning("Не удалось завершить операцию")
            await update.message.reply_text("Не удалось отправить отчет. Попробуйте позже.")
    else:
        await update.message.reply_text("Доступ запрещён.")

async def send_morning_reminder(context: ContextTypes.DEFAULT_TYPE):
    user_ids = get_allowed_users()
    for uid in user_ids:
        if uid in user_phone_map:
            try:
                await context.bot.send_message(chat_id=uid, text="⏰ Доброе утро! Не забудьте отправить данные: /send_info")
            except Exception:
                logging.warning("Не удалось завершить операцию")

async def post_init(application: Application):
    scheduler = AsyncIOScheduler()
    scheduler.add_job(send_morning_reminder, "cron", hour=8, minute=0, args=[application])
    scheduler.start()
    application.bot_data["scheduler"] = scheduler

async def ignore_nonprivate(update, context):
    from telegram.ext import ApplicationHandlerStop
    raise ApplicationHandlerStop


def main():
    try:
        app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).post_init(post_init).build()

        app.add_handler(MessageHandler(~filters.ChatType.PRIVATE, ignore_nonprivate), group=-1)
        app.add_handler(CommandHandler("start", start))
        # Обработчик отмены добавляется после ConversationHandler.
        app.add_handler(MessageHandler(filters.CONTACT, handle_contact))
        app.add_handler(CommandHandler("export_report", export_report))

        app.add_handler(ConversationHandler(
            entry_points=[CommandHandler("send_info", send_info)],
            states={
                SEND_YASLI: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_yasli_input)],
                SEND_SAD: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_sad_input)],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
        ))

        app.add_handler(ConversationHandler(
            entry_points=[CommandHandler("change_info", change_info)],
            states={
                CHANGE_YASLI: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_change_yasli_input)],
                CHANGE_SAD: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_change_sad_input)],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
        ))

        app.add_handler(ConversationHandler(
            entry_points=[CommandHandler("send_to_everyone", send_to_everyone)],
            states={SEND_MESSAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_broadcast_text)]},
            fallbacks=[CommandHandler("cancel", cancel)],
        ))

        app.add_handler(CommandHandler("cancel", cancel))
        print("Бот запущен...")
        app.run_polling()
    except Exception:
        logging.warning("Не удалось завершить операцию")
        raise

if __name__ == "__main__":
    main()
