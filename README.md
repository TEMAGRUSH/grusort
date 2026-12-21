<p align="center"><img src="assets/logo-256.png" width="120" alt="GRUSORT"></p>

# GRUSORT

[![CI](https://github.com/TEMAGRUSH/grusort/actions/workflows/ci.yml/badge.svg)](https://github.com/TEMAGRUSH/grusort/actions/workflows/ci.yml)

**GRUSORT** — сортёр папки «Загрузки»: локальный демон с настольным приложением. Ждёт, пока файл
докачается, раскладывает его по категориям (а при желании — по правилам: маска, размер, возраст),
ведёт историю в SQLite и умеет отменять перемещения. Полностью офлайн.

Windows / macOS / Linux.

![Главное окно](assets/screenshot-monitor.png)

## Возможности

- **Сортирует сам при запуске** — и не трогает папку без спроса, если файлов больше лимита
  (`sort_on_start_limit`, по умолчанию 500): показывает предупреждение и ждёт кнопки.
- **Правила важнее расширений.** Список правил: маски имён (`screenshot*`, `скрин*`), размер
  (`min_size_mb`, `max_size_mb`), возраст (`older_than_days`) и приоритет — первое совпадение
  выигрывает.
- **Ждёт готовности файла.** Размер должен не меняться `debounce_seconds` секунд;
  `.crdownload`, `.part`, `.tmp`, `.download` и lock-файлы Office игнорируются.
- **Переименование по шаблону** `{date}`, `{name}`, `{ext}`, `{category}`.
- **Коллизии имён:** `report.pdf` → `report_1.pdf`, `report_2.pdf`, …
- **История и отмена:** поиск, фильтр по статусу и периоду, «Выбрать все», откат выбранных
  строк или последних N — **всегда с предпросмотром списка файлов**, экспорт в CSV.
- **Тёмная тема**, горячие клавиши (`Ctrl+Z`, `Ctrl+F`, `Ctrl+A`, `F5`, `Esc`), контекстное меню
  в таблице истории (открыть папку, скопировать путь, отменить перемещение).
- **Статистика:** сводка, диаграмма-пончик по категориям, столбцы за 7 дней.
- **Устойчивость:** ошибка одного файла (занят, нет прав) логируется, работа продолжается.
- **Тесты:** 49 pytest-кейсов на ядро, сборка проверяется в GitHub Actions (Ubuntu + Windows,
  Python 3.10 и 3.12).

## Скриншоты

| История | Правила |
| --- | --- |
| ![История](assets/screenshot-history.png) | ![Правила](assets/screenshot-rules.png) |

| Статистика | Настройки |
| --- | --- |
| ![Статистика](assets/screenshot-stats.png) | ![Настройки](assets/screenshot-settings.png) |

Тёмная тема — та же вёрстка, отдельная палитра:

![Тёмная тема](assets/screenshot-dark.png)

## Скачать

Готовый `GRUSORT.exe` (Windows, без установки и без Python) — раздел
[**Releases**](releases). Запустите — рядом появится `config.yaml`.

## Установка из исходников

```bash
python -m pip install watchdog pyyaml
python gui.py            # приложение
python main.py run       # демон в терминале
python -m pytest         # тесты (нужен pytest)
```

Требуется Python 3.10+ (проверено на 3.10–3.12) и Tkinter.

## Команды CLI

```bash
python main.py run            # демон
python main.py sort-now       # разобрать папку один раз
python main.py undo [N]       # отменить последние N перемещений
python main.py dry-run        # прогон без перемещений
python main.py run --config /path/to/config.yaml
```

Коды возврата: `0` — успех, `1` — были ошибки при обработке, `2` — ошибка конфигурации.

## Конфигурация

```yaml
watch_dir: "~/Downloads"

categories:                       # категория -> расширения (запасное правило)
  documents: [pdf, docx, txt, md]
  images: [png, jpg, jpeg, svg, webp]
  video: [mp4, mkv, mov]
  archives: [zip, rar, 7z, tar, gz]
  programs: [exe, msi, dmg]

rules:                            # проверяются ДО расширений, сверху вниз
  - category: images
    title: "Скриншоты"
    patterns: ["screenshot*", "screen shot*", "скрин*"]
  - category: video
    title: "Большие видео"
    min_size_mb: 200
  - category: archives
    title: "Старые архивы"
    older_than_days: 30

rename:
  enabled: false
  template: "{date}_{name}.{ext}"

debounce_seconds: 4
dry_run: false
sort_on_start: true               # разбирать папку при запуске приложения
sort_on_start_limit: 500          # предохранитель: больше файлов — спросить
theme: light                      # light или dark
log_file: "~/.downloads_sorter/sorter.log"
history_db: "~/.downloads_sorter/history.db"
```

- `~` раскрывается, относительные пути считаются от папки конфига;
- у правила достаточно одного условия, пустые поля игнорируются;
- `min_size_mb` / `max_size_mb` — мегабайты, `older_than_days` — целые сутки;
- `sort_on_start_limit: 0` отключает предохранитель, `sort_on_start: false` — автосортировку;
- переименование применяется **до** перемещения, поэтому `undo` возвращает и прежнее имя.

## Горячие клавиши

| Клавиши | Действие |
| --- | --- |
| `Ctrl+Z` | отменить последнее перемещение (с предпросмотром) |
| `Ctrl+F` | перейти в историю и встать в поиск |
| `Ctrl+A` | выделить все строки с текущим фильтром |
| `F5` | обновить данные |
| `Esc` | снять выделение |
| `Ctrl+Tab` | следующая вкладка |

## Как это работает

1. `watchdog` сообщает о событиях в папке (нерекурсивно — только корень).
2. Событие кладёт файл в очередь; отдельный поток раз в секунду сверяет размер.
3. Размер не менялся `debounce_seconds` → файл проходит правила, затем классификацию по расширению.
4. Имя пересчитывается по шаблону, свободное имя получает суффикс `_N`.
5. `shutil.move` в `watch_dir/<категория>/`, запись в SQLite.
6. Ошибка ФС → до 5 повторов с интервалом debounce, затем запись в лог.

Файлы внутри папок категорий не обрабатываются никогда — это защита от рекурсии.

```
sorter/
├── gui.py           # приложение (Tkinter)
├── main.py          # CLI: run / sort-now / undo / dry-run
├── watcher.py       # watchdog + debounce по стабильности размера
├── classifier.py    # категория по расширению
├── rules.py         # правила: маски, размер, возраст, приоритет
├── renamer.py       # шаблон имени и очистка символов
├── mover.py         # перемещение, коллизии, запись в историю
├── config.py        # загрузка и валидация config.yaml
├── history.py       # SQLite: журнал, статистика, undo
├── tests/           # pytest
├── .github/workflows/ci.yml
├── assets/          # иконка и скриншоты
├── run_gui.cmd      # запуск GUI без консоли (Windows)
└── make_icon.py     # генерация иконки (Pillow, только для сборки)
```

## Сборка exe

```bash
pip install pyinstaller pillow
python make_icon.py
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name GRUSORT --icon assets/icon.ico ^
  --add-data "config.yaml;." --collect-submodules watchdog gui.py
```

## Автозапуск

- **Приложение:** тумблер «Автозапуск» во вкладке «Настройки» (Windows).
- **CLI:** systemd-юнит, `launchd`-plist и задача Планировщика — [docs/autostart.md](docs/autostart.md).

## Лицензия

MIT — см. [LICENSE](LICENSE).

---

*English:* GRUSORT is a local, offline download-folder sorter: YAML rules (name masks, size, age),
a desktop GUI, SQLite history with previewed undo, dark theme and a tested core.
`watchdog` + `PyYAML` only; the GUI uses the standard library.
