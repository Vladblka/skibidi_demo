const ROLE_LABELS: Record<string, string> = {
  owner: 'Собственник',
  ceo: 'Генеральный директор',
  cfo: 'Финансовый директор',
  treasurer: 'Руководитель казначейства',
  accountant: 'Главный бухгалтер',
  c_level: 'Другой C-level',
};

const EVENT_TYPE_LABELS: Record<string, string> = {
  rate_decision: 'Ключевая ставка',
  sanctions: 'Санкции и ограничения',
  commodity: 'Сырьевые рынки',
  regulation: 'Регулирование',
  tax: 'Налоги и сборы',
  logistics: 'Логистика',
  market: 'Рынок',
  other: 'Рынок',
};

export function roleLabel(role?: string | null): string {
  if (!role) return 'Пользователь';
  return ROLE_LABELS[role] ?? role;
}

export function eventTypeLabel(type?: string | null): string {
  if (!type) return 'Событие';
  return EVENT_TYPE_LABELS[type] ?? type.replace(/_/g, ' ');
}

export function initials(name?: string | null): string {
  const parts = (name ?? '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return parts
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase())
    .join('');
}

// Реранкер отдаёт технические причины вида «c1: отрасль компании…» и «балл реранкера 4/5».
export function humanReasons(reasons?: string[] | null): string[] {
  return (reasons ?? [])
    .map((r) => r.replace(/^c\d:\s*/, ''))
    .filter((r) => r && !r.startsWith('балл реранкера'));
}
