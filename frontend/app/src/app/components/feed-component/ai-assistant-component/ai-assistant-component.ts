import {
  Component,
  ElementRef,
  inject,
  input,
  effect,
  signal,
  viewChild,
} from '@angular/core';
import { FeedItem } from '../feed-component';
import { HttpClient } from '@angular/common/http';

interface ChatSource {
  title: string;
  url: string;
  quote?: string;
}

interface ChatMessage {
  role: 'user' | 'assistant';
  text: string;
  sources?: ChatSource[];
}

@Component({
  selector: 'app-ai-assistant-component',
  imports: [],
  templateUrl: './ai-assistant-component.html',
  styleUrl: './ai-assistant-component.scss',
})
export class AiAssistantComponent {
  private http = inject(HttpClient);
  readonly chatInput = viewChild<ElementRef<HTMLInputElement>>('input');
  readonly messagesBox = viewChild<ElementRef<HTMLElement>>('chatLog');

  data = input<FeedItem | null>(null);
  active = signal(false);
  messages = signal<ChatMessage[]>([]);
  loading = signal(false);

  constructor() {
    // При смене инсайта сбрасываем диалог и закрываем чат.
    effect(() => {
      this.data();
      this.messages.set([]);
      this.loading.set(false);
      this.active.set(false);
    });
  }

  changeState() {
    this.active.update((v) => !v);
  }

  sendQuestion() {
    const insight = this.data();
    const el = this.chatInput()?.nativeElement;
    const question = (el?.value ?? '').trim();
    if (!insight || !question || this.loading()) {
      return;
    }
    if (el) {
      el.value = '';
    }

    this.messages.update((m) => [...m, { role: 'user', text: question }]);
    this.loading.set(true);
    this.scrollToBottom();

    this.http
      .post<AskAnswer>(`api/insights/${insight.id}/ask`, { question })
      .subscribe({
        next: (answer) => {
          const sources: ChatSource[] = (answer.sources || [])
            .map((s: any) => ({
              title: s.title || s.url || '',
              url: s.url || '',
              quote: s.quote || '',
            }))
            .filter((s) => s.title);
          this.messages.update((m) => [
            ...m,
            { role: 'assistant', text: this.cleanAnswer(answer.answer), sources },
          ]);
          this.loading.set(false);
          this.scrollToBottom();
        },
        error: () => {
          this.messages.update((m) => [
            ...m,
            {
              role: 'assistant',
              text: 'Ой! Что-то пошло не так, попробуйте позже.',
            },
          ]);
          this.loading.set(false);
          this.scrollToBottom();
        },
      });
  }

  private scrollToBottom() {
    setTimeout(() => {
      const box = this.messagesBox()?.nativeElement;
      if (box) {
        box.scrollTop = box.scrollHeight;
      }
    });
  }

  // Убирает служебные маркеры-ссылки ML ([NEWS], [A1]…[A6]) из текста ответа:
  // в UI они не нужны — источники уже показаны отдельными чипами.
  private cleanAnswer(text: string): string {
    return text
      .replace(/\[(?:NEWS|A\d+)\]/g, '')
      .replace(/[ \t]{2,}/g, ' ')
      .trim();
  }
}

export interface AskAnswer {
  answer: string;
  sources: any[];
  insight_id: number;
}
