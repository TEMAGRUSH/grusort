# Сортёр загрузок

**Downloads Sorter** — локальный демон и настольное приложение, которое раскладывает папку
«Загрузки» по категориям: ждёт, пока файл докачается, определяет тип, при желании
переименовывает, переносит в подпапку и записывает всё в историю с возможностью отмены.

Работает полностью офлайн, без аккаунтов и облаков. Windows / macOS / Linux.

![Главное окно](assets/screenshot-monitor.png)

## Возможности

- **Ждёт готовности файла.** Файл трогается только после того, как его размер не менялся
  `debounce_seconds` секунд — недокачанные `.crdownload`, `.part`, `.tmp`, `.download`
  игнорируются, как и lock-файлы Office.
- **Категории по расширению.** Категория = имя подпапки внутри «Загрузок»; неизвестные
  расширения уходят в `other`.
- **Переименование по шаблону.** `{date}`, `{name}`, `{ext}`, `{category}`.
- **Коллизии имён.** `report.pdf` → `report_1.pdf`, `report_2.pdf`, …
- **История в SQLite и отмена.** `undo [N]` возвращает файл на исходное место (в том числе
  из интерфейса — по выбранным строкам).
- **Режим `dry-run`.** Показывает, что и куда ушло бы, ничего не перемещая.
- **Устойчивость.** Ошибка одного файла (занят, нет прав) логируется, работа продолжается.
- **Графическое приложение.** Монитор с живым логом, история, статистика, редактор настроек
  и категорий, автозапуск — без единой внешней зависимости (Tkinter).
- **CLI и GUI над одним ядром.** Один `config.yaml`, одна база истории.

## Скриншоты

| История | Статистика |
| --- | --- |
| ![История](assets/screenshot-history.png) | ![Статистика](assets/screenshot-stats.png) |

![Настройки](assets/screenshot-settings.png)

## Скачать

Готовый `DownloadsSorter.exe` (Windows, без установки, без Python) — в разделе
[**Releases**](../../releases). Распакуйте в любую папку и запустите: рядом появится
`config.yaml`, его можно править прямо в приложении.

## Установка из исходников

```bash
python -m pip install watchdog pyyaml
python gui.py          # графическое приложение
python main.py run     # демон в терминале
```

Требования: Python 3.10+ (проверено на 3.12), для GUI — сборка Python с Tkinter
(стандартная с python.org).

## Команды CLI

```bash
python main.py run            # демон: следить за папкой
python main.py sort-now       # разобрать текущее содержимое один раз
python main.py undo           # отменить последнее перемещение
python main.py undo 3         # отменить последние три
python main.py dry-run        # прогон без перемещений
python main.py run --config /path/to/config.yaml
```

Коды возврата: `0` — успех, `1` — были ошибки при обработке, `2` — ошибка конфигурации.

## Конфигурация

```yaml
watch_dir: "~/Downloads"          # папка наблюдения

categories:                       # категория -> расширения
  documents: [pdf, docx, txt, md, xlsx, pptx]
  images: [png, jpg, jpeg, svg, webp]
  video: [mp4, mkv, mov]
  audio: [mp3, flac, wav]
  archives: [zip, rar, 7z, tar, gz]
  programs: [exe, msi, dmg]

rename:
  enabled: false                  # включить переименование
  template: "{date}_{name}.{ext}" # {date} {name} {ext} {category}

debounce_seconds: 4               # стабильность размера, по умолчанию 4
dry_run: false                    # true — ничего не перемещать
log_file: "~/.downloads_sorter/sorter.log"
history_db: "~/.downloads_sorter/history.db"
```

- пути с `~` раскрываются, относительные считаются **от папки конфига**;
- `watch_dir` должен существовать (для `run` / `sort-now` / `dry-run`);
- одно расширение не может принадлежать двум категориям — побеждает первая;
- переименование применяется **до** перемещения: файл сразу переносится под новым именем,
  поэтому `undo` возвращает и исходное имя.

## Как это работает

1. `watchdog` сообщает о событиях в папке (нерекурсивно — только корень).
2. Событие кладёт файл в очередь; отдельный поток раз в секунду сверяет размер.
3. Размер не менялся `debounce_seconds` → файл классифицируется по расширению.
4. Имя пересчитывается по шаблону (если включено), свободное имя подбирается с суффиксом `_N`.
5. `shutil.move` в `watch_dir/<категория>/`, запись в SQLite.
6. Ошибка ФС → до 5 повторов с интервалом debounce, затем запись в лог.

```
sorter/
├── gui.py           # настольное приложение (Tkinter)
├── main.py          # CLI: run / sort-now / undo / dry-run
├── watcher.py       # watchdog + debounce по стабильности размера
├── classifier.py    # категория по расширению
├── renamer.py       # шаблон имени и очистка от недопустимых символов
├── mover.py         # перемещение, коллизии, запись в историю
├── config.py        # загрузка и валидация config.yaml
├── history.py       # SQLite: журнал, статистика, undo
├── config.yaml      # пример конфигурации
├── assets/          # иконка и скриншоты
├── run_gui.cmd      # запуск GUI без консоли (Windows)
└── make_icon.py     # генерация иконки (нужен Pillow, только для сборки)
```

## Сборка exe

```bash
pip install pyinstaller pillow
python make_icon.py
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name DownloadsSorter --icon assets/icon.ico ^
  --add-data "config.yaml;." --collect-submodules watchdog gui.py
```

Результат — `dist/DownloadsSorter.exe` (~12 МБ). При первом запуске рядом с exe создаётся
`config.yaml` из встроенного шаблона; история и лог по умолчанию лежат в `~/.downloads_sorter`.

## Автозапуск

- **Приложение:** тумблер «Автозапуск» во вкладке «Настройки» (Windows, кладёт ярлык в
  папку автозагрузки).
- **CLI:** systemd-юнит для Linux, `launchd`-plist для macOS и задача Планировщика для Windows —
  примеры в [docs/autostart.md](docs/autostart.md).

## Лицензия

MIT — см. [LICENSE](LICENSE).

---

*English:* a local, offline download-folder sorter with a desktop GUI, YAML rules, SQLite
history and undo. `watchdog` + `PyYAML` only; the GUI uses the standard library.
