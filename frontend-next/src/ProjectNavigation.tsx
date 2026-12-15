type Screen = 'Кейсы' | 'Рынок' | 'Игроки' | 'Чат' | 'Профиль' | 'Настройки' | 'Обновления' | 'Админка' | 'Апгрейд' | 'Инвентарь';

type Props = {
  screen: Screen;
  onNavigate: (screen: Screen) => void;
};

const groups = [
  { label: 'ЭКОНОМИКА', items: [
    { screen: 'Рынок' as const, label: 'Рынок', icon: '◈' },
    { screen: 'Инвентарь' as const, label: 'Инвентарь', icon: '▦' },
  ]},
  { label: 'СООБЩЕСТВО', items: [
    { screen: 'Игроки' as const, label: 'Игроки', icon: '◎' },
    { screen: 'Чат' as const, label: 'Чат', icon: '▤' },
  ]},
  { label: 'АККАУНТ', items: [
    { screen: 'Профиль' as const, label: 'Профиль', icon: '◉' },
    { screen: 'Настройки' as const, label: 'Настройки', icon: '⚙' },
  ]},
];

export default function ProjectNavigation({ screen, onNavigate }: Props) {
  return (
    <nav className="kd-navigation" aria-label="Навигация TOKYONIX">
      {groups.map(group => (
        <div className="kd-navigation-group" key={group.label}>
          <span className="kd-navigation-label">{group.label}</span>
          <div className="kd-navigation-items">
            {group.items.map(item => (
              <button
                type="button"
                key={item.screen}
                className={'kd-navigation-item' + (screen === item.screen ? ' is-active' : '')}
                aria-current={screen === item.screen ? 'page' : undefined}
                onClick={() => onNavigate(item.screen)}
              >
                <span className="kd-navigation-icon" aria-hidden="true">{item.icon}</span>
                <span>{item.label}</span>
                {screen === item.screen && <i className="kd-navigation-indicator" aria-hidden="true" />}
              </button>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );
}
