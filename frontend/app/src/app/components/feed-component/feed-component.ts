import { HttpClient } from '@angular/common/http';
import {
  ChangeDetectorRef,
  Component,
  DestroyRef,
  inject,
  OnInit,
  signal,
} from '@angular/core';
import { PercentPipe } from '@angular/common';
import { InsiteComponent } from './insite-component/insite-component';
import { AuthService } from '../../shared/auth/auth-service';
import { RouterLink } from '@angular/router';
import { AiAssistantComponent } from './ai-assistant-component/ai-assistant-component';
import { catchError, of, switchMap, timer } from 'rxjs';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { eventTypeLabel, initials, roleLabel } from '../../shared/labels';

const PRODUCT_LABELS: Record<string, string> = {
  rko: 'РКО',
  guarantees: 'Гарантии',
  loans: 'Кредиты',
  leasing: 'Лизинг',
  deposits: 'Депозиты',
  payroll: 'Зарплатный проект',
  factoring: 'Факторинг',
};

function formatRevenue(value: number | null | undefined): string {
  if (value == null || !isFinite(value)) {
    return '—';
  }
  if (value >= 1e12) {
    return (value / 1e12).toFixed(2).replace(/\.?0+$/, '') + ' трлн ₽';
  }
  if (value >= 1e9) {
    return (value / 1e9).toFixed(1).replace(/\.0$/, '') + ' млрд ₽';
  }
  if (value >= 1e6) {
    return (value / 1e6).toFixed(1).replace(/\.0$/, '') + ' млн ₽';
  }
  return value.toLocaleString('ru-RU') + ' ₽';
}

@Component({
  selector: 'app-feed-component',
  imports: [InsiteComponent, RouterLink, AiAssistantComponent, PercentPipe],
  templateUrl: './feed-component.html',
  styleUrl: './feed-component.scss',
})
export class FeedComponent implements OnInit {
  private http = inject(HttpClient);
  private cdr = inject(ChangeDetectorRef);
  private auth = inject(AuthService);
  private destroyRef = inject(DestroyRef);

  public feed: FeedItem[] = [];
  public insite = signal<FeedItem | null>(null);
  public clientContext = signal<any>(null);
  public dismissedNotice = signal('');
  private noticeTimer: ReturnType<typeof setTimeout> | undefined;

  ngOnInit(): void {
    this.destroyRef.onDestroy(() => clearTimeout(this.noticeTimer));

    // Первый запрос — сразу (timer(0, …)), дальше поллинг каждые 5 секунд.
    timer(0, 5000)
      .pipe(
        switchMap(() =>
          this.http.get<{ items: any[] }>('/api/feed').pipe(
            catchError(() => of({ items: [] }))
          )
        ),
        takeUntilDestroyed(this.destroyRef)
      )
      .subscribe({
        next: (data) => {
          this.feed = data.items;
          const current = this.insite();
          // Если выбранная карточка пропала из ленты (например, «Не интересует»),
          // показываем следующую, а не устаревший инсайт.
          if (current && !this.feed.some((item) => item.id === current.id)) {
            this.insite.set(this.feed[0] ?? null);
          } else if (!current && this.feed.length) {
            this.insite.set(this.feed[0]);
          }
          this.cdr.detectChanges();
        },
      });

    // Данные о компании/пользователе для шапки и панели профиля.
    this.http
      .get<{ context: any }>('/api/clients/me/context')
      .pipe(
        catchError(() => of({ context: null })),
        takeUntilDestroyed(this.destroyRef)
      )
      .subscribe({
        next: (res) => {
          this.clientContext.set(res.context);
          this.cdr.detectChanges();
        },
      });
  }

  renderInside(item: FeedItem): void {
    this.insite.set(item);
  }

  getUsername() {
    return this.auth.user?.full_name;
  }

  avatarLetters(): string {
    return initials(this.getUsername());
  }

  getRole() {
    return roleLabel(this.auth.user?.role);
  }

  getEventTypeLabel(type?: string | null): string {
    return eventTypeLabel(type);
  }

  getCompanyName(): string {
    return this.clientContext()?.company?.name ?? '—';
  }

  getIndustry(): string {
    const company = this.clientContext()?.company;
    return company?.industry ?? company?.okved_name ?? '—';
  }

  getRegion(): string {
    const c = this.clientContext()?.company;
    if (!c) return '—';
    return [c.city, c.region].filter(Boolean).join(', ') || '—';
  }

  getRevenue(): string {
    return formatRevenue(this.clientContext()?.company?.revenue);
  }

  getProducts(): string[] {
    const products = this.clientContext()?.products;
    if (!products) return [];
    return Object.keys(PRODUCT_LABELS)
      .filter((key) => products[key])
      .map((key) => PRODUCT_LABELS[key]);
  }

  getRoleFocus(): string[] {
    return (this.clientContext()?.role_focus ?? []).slice(0, 4);
  }

  sendFeedback(value: number): void {
    const item = this.insite();
    if (!item) return;
    const next = item.feedback === value ? 0 : value;
    this.http
      .post<FeedbackResponse>(`/api/insights/${item.id}/feedback`, {
        value: next,
      })
      .subscribe({
        next: (res) => {
          // «Не интересует»: бэкенд помечает инсайт как dismissed и убирает из /api/feed.
          if (res.removed) {
            this.removeFromFeed(item.id);
            return;
          }
          const updated = { ...item, feedback: res.feedback };
          this.insite.set(updated);
          this.feed = this.feed.map((i) => (i.id === updated.id ? updated : i));
          this.cdr.detectChanges();
        },
        error: () => {},
      });
  }

  private removeFromFeed(id: number): void {
    this.feed = this.feed.filter((i) => i.id !== id);
    if (this.insite()?.id === id) {
      this.insite.set(this.feed[0] ?? null);
    }
    this.dismissedNotice.set('Новость убрана из вашей подборки');
    clearTimeout(this.noticeTimer);
    this.noticeTimer = setTimeout(() => {
      this.dismissedNotice.set('');
      this.cdr.detectChanges();
    }, 4000);
    this.cdr.detectChanges();
  }
}

export interface FeedEvent {
  id: number;
  url: string;
  title: string;
  event_type: string;
}

export interface AiInterpretation {
  what_happened: string;
  why_for_this_company: string;
  risks: string[];
  opportunities: string[];
  possible_actions: string[];
  confidence: number;
}

export interface FeedItem {
  id: number;
  relevance_score: number;
  relevance_reasons: string[];
  event: FeedEvent;
  feedback: number | null;
  bank_view: FeedBank | null;
  ai_interpretation: AiInterpretation;
  created_at: string;
}

export interface FeedResponse {
  items: FeedItem[];
  total: number;
  note: string;
}

export interface FeedbackResponse {
  insight_id: number;
  feedback: number | null;
  removed: boolean;
}

export interface FeedBank {
  label: string;
  quotas: any[];
  sources: string[];
  text: string;
}
