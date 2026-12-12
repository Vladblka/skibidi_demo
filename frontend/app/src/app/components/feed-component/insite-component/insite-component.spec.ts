import { ComponentFixture, TestBed } from '@angular/core/testing';

import { InsiteComponent } from './insite-component';
import { FeedItem } from '../feed-component';

const ITEM: FeedItem = {
  id: 1,
  relevance_score: 0.9,
  relevance_reasons: ['c1: отрасль компании'],
  feedback: null,
  event: {
    id: 1,
    url: 'https://example.com/news',
    title: 'Тестовая новость',
    event_type: 'rate_decision',
  },
  bank_view: { label: 'Аналитика', quotas: [], sources: [], text: 'Текст' },
  ai_interpretation: {
    what_happened: 'Что произошло',
    why_for_this_company: 'Почему важно',
    risks: ['Риск'],
    opportunities: ['Возможность'],
    possible_actions: ['Действие'],
    confidence: 0.8,
  },
  created_at: '2026-12-11T10:40:00+07:00',
};

describe('InsiteComponent', () => {
  let component: InsiteComponent;
  let fixture: ComponentFixture<InsiteComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [InsiteComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(InsiteComponent);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('emits feedback when a reaction button is clicked', async () => {
    fixture.componentRef.setInput('data', ITEM);
    await fixture.whenStable();

    const emitted: number[] = [];
    component.feedbackChange.subscribe((value) => emitted.push(value));

    const button = fixture.nativeElement.querySelector(
      '.feedback__btn--up'
    ) as HTMLButtonElement;
    button.click();

    expect(emitted).toEqual([1]);
  });

  it('marks the saved reaction as active', async () => {
    fixture.componentRef.setInput('data', { ...ITEM, feedback: 1 });
    await fixture.whenStable();

    const button = fixture.nativeElement.querySelector(
      '.feedback__btn--up'
    ) as HTMLButtonElement;
    expect(button.classList).toContain('feedback__btn--active');
    expect(button.getAttribute('aria-pressed')).toBe('true');
  });
});
