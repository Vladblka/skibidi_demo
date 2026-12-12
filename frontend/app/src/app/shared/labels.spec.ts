import { describe, expect, it } from 'vitest';
import { eventTypeLabel, humanReasons, initials, roleLabel } from './labels';

describe('labels', () => {
  it('maps roles and event types with a readable fallback', () => {
    expect(roleLabel('cfo')).toBe('Финансовый директор');
    expect(roleLabel()).toBe('Пользователь');
    expect(eventTypeLabel('rate_decision')).toBe('Ключевая ставка');
    expect(eventTypeLabel('custom_event')).toBe('custom event');
  });

  it('strips technical prefixes from reranker reasons', () => {
    expect(
      humanReasons([
        'c1: отрасль компании',
        'балл реранкера 4/5',
        'c5: конкретный факт',
      ])
    ).toEqual(['отрасль компании', 'конкретный факт']);
  });

  it('builds initials from the first two words', () => {
    expect(initials('Сергей Смирнов')).toBe('СС');
    expect(initials('  ')).toBe('?');
  });
});
