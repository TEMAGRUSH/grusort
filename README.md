# GRUSORT

**GRUSORT** — сортёр папки «Загрузки»: локальный демон с настольным приложением. Он ждёт,
пока файл докачается, раскладывает его по категориям, может переименовать по шаблону,
ведёт историю в SQLite и позволяет отменить перемещение.

Полностью офлайн, без аккаунтов и облаков. Windows / macOS / Linux.

![Главное окно](assets/screenshot-monitor.png)

## Возможности

- **Сортирует сам при запуске.** Открыли приложение — оно сразу разбирает то, что накопилось
  в папке, без лишних кнопок (отключается тумблером «Автосортировка»).
- **Ждёт готовности файла.** Размер должен не меняться `debounce_seconds` секунд;
  `.crdownload`, `.part`, `.tmp`, `.download` и lock-файлы Office игнорируются.
- **Категории по расширению.** Категория — это подпапка внутри «Загрузок», неизвестное → `other`.
- **Переименование по шаблону:** `{date}`, `{name}`, `{ext}`, `{category}`.
- **Коллизии имён:** `report.pdf` → `report_1.pdf`, `report_2.pdf`, …
- **История и отмена:** таблица всех перемещений, поиск, фильтры «Все / Активные / Отменённые»,
  **«Выбрать все»**, откат выбранных строк или последних N, экспорт в CSV.
- **Статистика:** сводка, диаграмма по категориям, столбцы за 7 дней.
- **Настройки в окне:** папка, debounce, dry-run, шаблон, лог, база, автозапуск,
  редактор категорий; сохранение и валидация тем же кодом, что и в CLI.
- **Устойчивость:** ошибка одного файла (занят, нет прав) логируется, работа продолжается.
- **CLI и GUI над одним ядром:** один `config.yaml`, одна база истории.

## Скриншоты

| История | Статистика |
| --- | --- |
| ![История](assets/screenshot-history.png) | ![Статистика](assets/screenshot-stats.png) |

![Настройки](assets/screenshot-settings.png)

## Скачать

Готовый `GRUSORT.exe` (Windows, без установки и без Python) — в разделе
[**Releases**](releases). Запустите — рядом появится `config.yaml`, его можно править
прямо в приложении.

## Установка из исходников

```bash
python -m pip install watchdog pyyaml
python gui.py            # приложение
python main.py run       # демон в терминале
```

Нужен Python 3.10+ (проверено на 3.12) и Tkinter (стандартная сборка с python.org).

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

debounce_seconds: 4               # стабильность размера файла
dry_run: false                    # true — ничего не перемещать
sort_on_start: true               # разбирать папку сразу при запуске
log_file: "~/.downloads_sorter/sorter.log"
history_db: "~/.downloads_sorter/history.db"
```

- `~` раскрывается, относительные пути считаются **от папки конфига**;
- `watch_dir` должен существовать (для `run` / `sort-now` / `dry-run`);
- одно расширение не может быть в двух категориях — побеждает первая;
- переименование применяется **до** перемещения: файл сразу переносится под новым именем,
  поэтому `undo` возвращает и прежнее имя.

## Как это работает

1. `watchdog` сообщает о событиях в папке (нерекурсивно — только корень).
2. Событие кладёт файл в очередь; отдельный поток раз в секунду сверяет размер.
3. Размер не менялся `debounce_seconds` → файл классифицируется по расширению.
4. Имя пересчитывается по шаблону (если включено), свободное имя получает суффикс `_N`.
5. `shutil.move` в `watch_dir/<категория>/`, запись в SQLite.
6. Ошибка ФС → до 5 повторов с интервалом debounce, затем запись в лог.

```
sorter/
├── gui.py           # приложение (Tkinter): монитор, история, статистика, настройки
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

Результат — `dist/GRUSORT.exe` (~12 МБ). При первом запуске рядом с exe создаётся
`config.yaml`; история и лог по умолчанию лежат в `~/.downloads_sorter`.

## Автозапуск

- **Приложение:** тумблер «Автозапуск» во вкладке «Настройки» (Windows).
- **CLI:** systemd-юнит, `launchd`-plist и задача Планировщика — примеры в
  [docs/autostart.md](docs/autostart.md).

## Лицензия

MIT — см. [LICENSE](LICENSE).

---

*English:* GRUSORT is a local, offline download-folder sorter with a desktop GUI, YAML rules,
SQLite history and undo. It auto-sorts the folder on launch, waits for downloads to finish and
never touches unfinished files. `watchdog` + `PyYAML` only; the GUI uses the standard library.
