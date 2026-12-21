# opencode-ark

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)

[English](./README.md)

Комплект обвязки для [OpenCode](https://opencode.ai): флот агентов с фиксированными
ролями, база знаний на markdown с лексическим поиском, набор инструментов и рантуков и
стандарт верификации. Только стандартная библиотека Python — ничего устанавливать не
нужно.

## Иерархия агентов

```mermaid
flowchart TB
    U(["Пользователь"]) --> ORC

    subgraph J["Ярус суждения · zai-coding-plan/glm-5.4"]
        ORC["orchestrator<br/>триаж · декомпозиция · слияния"]
        TL["techlead<br/>одна задача от начала до конца<br/>реализация → ревью"]
        ALX["alex<br/>спецификации"]
        MIKE["mike<br/>отладка по первопричине"]
    end

    subgraph R["Рядовой ярус · deepseek/deepseek-flash"]
        ANDY["andy-swe<br/>реализация"]
        BORIS["boris-qa<br/>независимое ревью"]
        LILY["lily-research<br/>исследование, только чтение"]
        MAINY["mainy<br/>поддержка базы знаний"]
    end

    ORC -->|"запрос спецификации"| ALX
    ALX -.->|"спецификация"| ORC
    ORC -->|"чартер + worktree"| TL
    TL --> ANDY
    TL --> MIKE
    TL --> LILY
    TL --> BORIS
    ANDY -->|"прямое ревью"| BORIS
    BORIS -.->|"PASS / FAIL"| TL
    TL -.->|"DONE + вердикт"| ORC
    ORC --> MAINY

    classDef judgment fill:#eaf4ff,stroke:#1f6feb,color:#111
    classDef routine fill:#f1fff3,stroke:#2e7d32,color:#111
    classDef user fill:#f6f8fa,stroke:#57606a,color:#111
    class ORC,TL,ALX,MIKE judgment
    class ANDY,BORIS,LILY,MAINY routine
    class U user
```

Orchestrator общается с пользователем и сливает ветки задач; каждый techlead ведёт одну
задачу в собственном worktree git и запускает цикл «реализация → ревью», в котором автор
никогда не ревьюит свою работу. Все агенты пользуются общей базой знаний (`ark_kb`) и
набором инструментов (`ark_tb`).

## Структура

| Путь | Что это |
| --- | --- |
| `project_seed/` | Сид: всё, что нужно новому проекту. Эта директория — то, что собирает обвязка; хранится дословно. |
| `project_seed/AGENTS.md` | Правила, которые каждый агент читает в начале сессии: рабочий цикл, жёсткие ограничения, дисциплина git, роли, определение готовности, онбординг и проектный раздел §8, который заполняет агент. |
| `project_seed/.opencode/agents/` | Флот: orchestrator → techlead → `andy-swe` (реализация), `boris-qa` (независимое ревью), `lily-research` (исследование только на чтение), `mike` (отладка); `alex` пишет спецификации, `mainy` поддерживает базу знаний. |
| `project_seed/.opencode/skills/` | Скиллы: systematic-debugging, git-worktrees, skill-curation, entry-maintenance, web-search. |
| `project_seed/.opencode/engine.py`, `kb_cli.py`, `mcp_*.py` | Движок базы знаний (поиск BM25, жизненный цикл записей, корзина предложений), его CLI и два MCP-сервера, `ark_kb` и `ark_tb`. |
| `project_seed/.opencode/toolbox/` | Карточки инструментов и рантуков (`kb-cli`, `kb-consolidation`). |
| `project_seed/.opencode/QA.md` | Стандарт верификации, по которому работают ревьюеры. |
| `project_seed/.opencode/LICENSE` | Лицензия комплекта — едет вместе с ним, чтобы каждая копия несла уведомление. |
| `project_seed/README.md` | Инструкции первого запуска, которым агент следует в новом проекте. |

База знаний (`project_seed/.opencode/knowledge/`) и корзина предложений поставляются
пустыми намеренно: они хранят состояние конкретного проекта и рабочей станции и не
входят в обвязку.

## Быстрый старт

1. Посейте **новый** проект из клона этого репозитория:

   ```sh
   rsync -a project_seed/ /path/to/new-project/
   ```

   Для **существующего** проекта сохраните его собственный README:
   `rsync -a --exclude README.md project_seed/ /path/to/project/` и укажите агенту на
   шаги первого запуска в `project_seed/README.md`.

2. Создайте виртуальное окружение проекта (на нём работают MCP-серверы):

   ```sh
   cd /path/to/new-project && python3 -m venv .venv
   ```

3. Запустите OpenCode в проекте. Агент читает `AGENTS.md`, следует `README.md`
   (первый запуск), расспрашивает вас о проекте и заполняет `AGENTS.md` §8.

В посеянном проекте комплект — локальное состояние рабочей станции: `.gitignore` сида
не даёт `.opencode/` и `AGENTS.md` попасть в историю этого проекта.

## Перед первым запуском

- **Модели.** Агенты закрепляют двух провайдеров: `zai-coding-plan/glm-5.4` для ролей,
  где нужно суждение (orchestrator, techlead, alex, mike), и `deepseek/deepseek-flash`
  для рядовых ролей. Замените строки `model:` в `project_seed/.opencode/agents/*.md` на
  провайдеров, которые есть у вас.
- **Веб-поиск.** Скилл `web-search` рассчитан на MCP-сервер Perplexity; поправьте его,
  если используете другой поисковый бэкенд.
- **Трекер задач.** `AGENTS.md` §8.5 ссылается на внешний каталог трекера; при онбординге
  адаптируйте §8 под свою схему.

## Проверки

```sh
.venv/bin/python .opencode/engine_test.py && .venv/bin/python .opencode/mcp_smoke.py
```

Обе выполняются за секунды и требуют только стандартную библиотеку; см. `AGENTS.md` §8.1.

## Обновление сида

`project_seed/` повторяет директорию `export/` обвязки. Чтобы обновить его, скопируйте
новую сборку поверх и добавьте комплект принудительно — собственный `.gitignore` сида
игнорирует `.opencode/` и `AGENTS.md`, поэтому обычный `git add -A` их не видит:

```sh
rsync -a export/ project_seed/
git add -f project_seed/.opencode project_seed/AGENTS.md
git add -A
```
