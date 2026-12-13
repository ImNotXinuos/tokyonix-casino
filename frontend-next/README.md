# TOKYONIX NEXT — Engine Lab

Изолированный frontend-прототип. Он не подключён к текущему Telegram Mini App и не меняет действующие backend/API/БД.

## Стек
- React + TypeScript — интерфейс и компоненты.
- Vite — сборка.
- PixiJS — отдельная WebGL-сцена.
- pixi-filters MotionBlurFilter — направленное размытие движения.
- GSAP — временные шкалы и переходы.

## Запуск локально
- cd frontend-next
- npm install
- npm run dev

## Сборка
- npm run build

Сборка направлена в static/next-engine, но не подключается к текущему приложению автоматически. Для Telegram-тестирования потребуется отдельный маршрут/переключатель после проверки API-совместимости и производительности на Android.

## Производительность
Стенд показывает FPS браузерного кадра и позволяет отдельно включать/выключать motion blur и GPU-сцену. FPS сам по себе не доказывает отсутствие лагов: дополнительно нужно измерить GPU/CPU, память, нагрев и работу в Telegram WebView на реальном телефоне.
## Telegram preview

After the PR is merged and Render successfully deploys the new build, send `/next` to the bot. It returns a separate Telegram Web App button that opens `/static/next-engine/index.html`. The normal `/start` button continues to open the existing casino.

The preview is visual-only and uses a fake balance; it does not call production account or economy APIs.
