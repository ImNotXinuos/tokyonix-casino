# TOKYONIX NEXT — основной интерфейс

React + TypeScript интерфейс Telegram Mini App. Основной адрес приложения открывает эту сборку; она использует действующие серверные API TOKYONIX и PostgreSQL.

## Стек
- React + TypeScript — интерфейс и компоненты.
- Vite — сборка в `static/next-engine`.
- GSAP и PixiJS — визуальные эффекты и сцены.
- Telegram Web App — авторизация через initData.

## Локальный запуск
- `cd frontend-next`
- `npm install`
- `npm run dev`

## Сборка
- `npm run build`

Render выполняет сборку перед запуском FastAPI. Главный маршрут `/` отдаёт `static/next-engine/index.html`.

## Архитектура
Новый интерфейс использует серверные API для авторизации, профиля, баланса, кейсов, рынка, инвентаря, апгрейда, Live Drop, игроков, чата и администрирования. Старые игровые экраны удаляются; серверные данные аккаунтов и предметов остаются без изменений.
