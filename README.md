# Александр Коновалов

**ИИ-инженер · Компьютерное зрение, обработка естественного языка и автоматизация**

Разрабатываю инструменты для обработки видео, интегрирую языковые модели в приложения и исследую, как меняется качество алгоритмов на реальных данных.

[Исследование водяных знаков](RESEARCH.md) · [Классификация текстов](https://github.com/Sunchiezo38/HW_2_2025-Konovalov_Aleksandr) · [Видеомонтаж](projects/karton-phonk) · [Telegram и LLM](projects/nanogpt-telegram)

## Исследования и машинное обучение

### Цифровые водяные знаки в видео · МИЭМ НИУ ВШЭ

Можно ли прочитать скрытое сообщение, если видео показали на мониторе и пересняли на смартфон? В команде из трёх авторов я работал над алгоритмом встраивания информации в видеопоследовательности.

В одной серии экспериментов удалось восстановить **все 35 бит в четырёх из шести записей**. Для синхронизации использовали эталонное видео, а при выборе варианта восстановления знали исходное сообщение. Как метод работает с неизвестным сообщением, нужно оценивать отдельно.

Я соавтор и один из правообладателей программы *Screen capture-resistant DWM for videos*. Свидетельство Роспатента **№ 2026667787 от 9 июня 2026 года**.

[Разбор эксперимента](RESEARCH.md) · [Код и материалы работы](https://github.com/Sunchiezo38/wm_video) · [VWM-2293 v5](https://github.com/Sunchiezo38/wm2293-cloud-v5/blob/master/README_v5.md)

| Проект | Задача и результат |
| --- | --- |
| [Анализ тональности отзывов на IMDb](https://github.com/Sunchiezo38/HW_2_2025-Konovalov_Aleksandr) | После одной эпохи дообучения BERT на тестовой выборке получил долю верных ответов **91,06%** и **F1 0,9134**. [Сохранённые метрики](https://github.com/Sunchiezo38/HW_2_2025-Konovalov_Aleksandr/blob/main/notebooks/outputs/part2_bert/metrics.json) |
| [Поиск дефектов на изображениях](https://github.com/Sunchiezo38/Algorithms-for-fast-nearest-neighbor-search-for-problems-of-detecting-anomalies-in-images) | Сравнил методы поиска ближайших соседей на фрагментах изображений MVTec AD. Измерял скорость поиска и качество обнаружения аномалий по ROC AUC. |
| [Сегментация изображений](https://github.com/Sunchiezo38/HW_1_2025-Alex-Konovalov) | Исследовал, как кластеризация K-Means разделяет изображение на области. |

## Chroma Studio · удаление зелёного фона

Тонкие нити баскетбольной сетки легко потерять при удалении фона. Модель оценивает прозрачность пограничных пикселей и уменьшает зелёный оттенок на краях объекта. Справа результат на клетчатой подложке.

![Слева мяч и кольцо на зелёном фоне, справа результат обработки](projects/chroma-studio/examples/guide-comparison.jpg)

[Алгоритм и обучение](projects/chroma-studio) · [PNG с прозрачностью](projects/chroma-studio/examples/basket-cut.png) · [Исходное видео](projects/chroma-studio/examples/basket-screen.mp4) · [Результат в WebM](projects/chroma-studio/examples/basket-cut.webm)

## Видео, речь и языковые модели

| Проект | Как работает |
| --- | --- |
| [Karton Phonk](projects/karton-phonk) | Подбирает фрагменты видео, совмещает переходы с ритмом и собирает ролик через FFmpeg. Демонстрация на синтетических данных создаёт 24-секундный клип без ключей API. |
| [Витим Live](projects/vitim-live) | Превращает подтверждённые оператором события баскетбольного матча в голосовые комментарии для OBS. Удаляет повторы и пропускает реплики, которые уже опоздали к эфиру. |
| [Telegram-бот с NanoGPT](projects/nanogpt-telegram) | Ведёт отдельную историю для каждого пользователя, учитывает суточные лимиты и проверяет повторную доставку сообщений через SQLite. |
| [GPU Switcher](projects/gpu-switcher) | Освобождает видеокарту для запроса к Ollama или LM Studio, проверяет выгрузку модели и возобновляет фоновый процесс в Windows. |

### Ещё проекты по обработке видео и звука

- [AI Moto Video Editor](https://github.com/Sunchiezo38/ai-moto-video-editor/tree/feat/universal-video-editor-service) — локальный редактор мотоблогов. Строит каталог событий, подбирает планы и поддерживает продолжение работы с сохранённого этапа.
- [Insta360 Shorts Engine](projects/insta360-shorts-engine) — планирование монтажа из панорамной съёмки. Модуль сопоставляет смену планов с ритмом и сглаживает повороты камеры.
- [Karton Motion Studio](https://github.com/Sunchiezo38/karton-motion-studio) — короткие ролики, анимация и синхронизированные с речью субтитры.
- [Mega Kartoon Film Shorts](https://github.com/Sunchiezo38/mega-kartoon-film-shorts) — монтаж по сценам с проверкой субтитров через локальное распознавание речи и кадрированием по лицам.
- [Math Content Farm](https://github.com/Sunchiezo38/math-content-farm) — конвейер математических видео от раскадровки через Manim и озвучку до контроля итоговых кадров.
- [Генерация сценарных музыкальных миксов](https://github.com/Sunchiezo38/Diploma) — исследовательский проект с программой генерации, экспериментами и результатами рендера.

## Прикладные сервисы

[Лисиха · VPNMK](projects/vpnmk) — автономная демонстрация выбора маршрута по задержке и загрузке. Алгоритм закрепляет решение за сеансом и отбрасывает устаревшие измерения.

[Rep Desk](https://github.com/Sunchiezo38/rep-desk) — интерактивная онлайн-доска для занятий по математике, TypeScript и Python.

[Доброе кафе](projects/dobroe-cafe-bot) — Telegram-бот для ежедневного учёта посещаемости дошкольных групп. Принимает отчёты, проверяет повторные отправки, обновляет Excel и по желанию ведёт журнал изменений в Google Таблицах. [Семь автономных тестов](projects/dobroe-cafe-bot/test_reports.py) проверяют запись и исправление данных на вымышленных примерах.

## Инструменты и прототипы

- [Lisikha Probe](https://github.com/Sunchiezo38/Manim/tree/main) — диагностика Wi-Fi и мобильного подключения на Android, Kotlin.
- [Karton Phone](projects/karton-phone) — локальное исследование доступности интерфейса Android, Java.
- [Corner Monitor](projects/corner-monitor) — виджет для мониторинга CPU, GPU и памяти в Windows, C# и PowerShell.
- [CMD Paste](projects/cmd-paste) — построчная вставка команд в консоль с ручным подтверждением, C и Win32.
- [Karton Heat](projects/karton-heat) — параметрическое моделирование трёх вариантов компоновки оборудования в Blender, Python.
- [Учебная презентация по SQL](https://github.com/Sunchiezo38/HW_4_2025-Alex-Konovalov).

## Как запустить тесты

В этой ветке собраны двенадцать проектов. Для остальных работ приведены прямые ссылки на репозитории. [Скрипт проверки](check.py) запускает автономные тесты шести Python-проектов. Для повторения проверки в Linux понадобятся Python 3.12, FFmpeg с libx264 и ffprobe.

```bash
git clone --branch portfolio --single-branch https://github.com/Sunchiezo38/Manim.git ai-portfolio
cd ai-portfolio
python3 -m venv .venv
source .venv/bin/activate
python -m pip install numpy scipy Pillow pandas openpyxl
python check.py
```

При проверке в Linux прошли 109 тестов, один тест пропущен из-за зависимости от Windows. Отдельно выполнены [13 проверок логики на C](projects/cmd-paste). Интерфейсы Windows и Android, сцены Blender и обращения к внешним сервисам требуют отдельных проверок.
