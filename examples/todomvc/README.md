# Проверка TodoMVC в Ocean TMS

Цель примера — отличить проблему фильтра от потери данных. Проверяем [сборку JavaScript ES6](https://github.com/tastejs/todomvc/tree/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/examples/javascript-es6/dist) по [требованиям из той же версии](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L80-L122). Файлы приложения загружаются отдельно. В репозитории Ocean хранится собственный [набор из пяти тестов](test_todomvc.py).

## Сначала составьте план проверки

В проекте откройте «ИИ-мастерская», выберите TodoMVC и нажмите «Загрузить пример». Слева появится требование, справа учебный черновик. Его можно пройти вручную. Этот текст подготовлен заранее.

Если [подключены модели](../../docs/assistant.md), предложите автору составить собственный тест по требованию. Отправьте отредактированный вариант рецензенту. В чате спросите, как отличить сбой фильтрации от потери состояния. Каждая отправка требует подтверждения. Результат прогона и код приложения модели автоматически не передаются.

| ID | Раздел спецификации | Что проверить |
|---|---|---|
| TM-01 | [Создание](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L86-L88) | Пробелы по краям удаляются, пустая задача не создаётся |
| TM-02 | [Редактирование](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L94-L106) | Escape отменяет изменение, пустое название удаляет задачу |
| TM-03 | [Сохранение и фильтры](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L116-L122) | После перезагрузки в Active остаётся B, в Completed находится A |
| TM-04 | [Счётчик и очистка](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L108-L114) | Счётчик учитывает активные задачи, очистка удаляет только завершённые |
| TM-05 | [Смена фильтра](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/app-spec.md#L120-L122) | Та же пара задач без перезагрузки показывает B в Active и A в Completed |

## Запуск

Выполните из корня репозитория в Bash. Понадобятся curl, Docker и доступ на запись в каталог отчётов у пользователя контейнера с UID 1000. Сеть нужна для первоначальной сборки и скачивания. Тест проверяет SHA-256 каждого файла перед загрузкой страницы в Chromium. Внешние запросы браузера блокируются.

```bash
set -eu
rev=ff43b02e59dfa604386bb382034b2cd07c2bcd8a
out="$PWD/test-results/todomvc"
mkdir -p "$out/dist" "$out/results"
for name in index.html app.bundle.js app.css base.js
do
  curl -fsSL "https://raw.githubusercontent.com/tastejs/todomvc/$rev/examples/javascript-es6/dist/$name" -o "$out/dist/$name"
done
docker build -t ocean-todomvc-check:local -f e2e/Dockerfile .
docker run --rm --network=none --cap-drop=ALL --security-opt=no-new-privileges \
  --read-only --tmpfs /tmp --shm-size=512m --user 1000:1000 \
  -v "$out/dist:/dist:ro" -v "$PWD/examples/todomvc:/checks:ro" \
  -v "$PWD/packages/tms-pytest:/plugin:ro" -v "$out/results:/results" \
  -e PYTHONPATH=/plugin -e CI_COMMIT_SHA="$rev" -e TMS_RUN_NAME=TodoMVC \
  -w /checks ocean-todomvc-check:local uv run --offline --no-project python -m pytest \
  -p no:cacheprovider -p tms_pytest.plugin -p pytest_playwright.pytest_playwright \
  --browser chromium --output=/results/traces --screenshot only-on-failure \
  --tms-output=/results/ocean --junitxml=/results/todomvc.xml --tb=short /checks/test_todomvc.py
```

В проекте Ocean откройте «Интеграции», нажмите «Выбрать ZIP» и укажите `test-results/todomvc/results/ocean/tms-main.zip`. Файл `test-results/todomvc/results/todomvc.xml` предназначен для CI. Пакет содержит идентификаторы автоматизации. Он не создаёт утверждённые версии ручных кейсов.

## Сверка после выполнения

В проверенной сборке четыре теста прошли. TM-03 завершился ошибкой, поэтому команда возвращает код 1. Перед перезагрузкой видна B, после неё список пуст. В контрольном TM-05 фильтры срабатывают. Снимки до и после входят в ZIP. Последний шаг TM-03 с переходом в Completed не выполнялся. [Реализация хранилища](https://github.com/tastejs/todomvc/blob/ff43b02e59dfa604386bb382034b2cd07c2bcd8a/examples/javascript-es6/src/store.js#L1-L28) держит данные в памяти страницы. Вывод относится только к этой реализации и версии.

Для повторной проверки загрузите тот же архив ещё раз и убедитесь, что прогон и вложения не продублировались. Новый запуск тестов создаёт новый идентификатор прогона.
