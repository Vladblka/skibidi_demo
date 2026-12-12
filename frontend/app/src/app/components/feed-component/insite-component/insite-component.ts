import { Component, computed, input, output } from '@angular/core';
import { DatePipe, PercentPipe } from '@angular/common';
import { FeedItem } from '../feed-component';
import { eventTypeLabel, humanReasons } from '../../../shared/labels';

@Component({
  selector: 'app-insite-component',
  imports: [DatePipe, PercentPipe],
  templateUrl: './insite-component.html',
  styleUrl: './insite-component.scss',
})
export class InsiteComponent {
  data = input<FeedItem | null>(null);
  readonly feedbackChange = output<number>();

  readonly eventTypeLabel = eventTypeLabel;
  readonly reasons = computed(() => humanReasons(this.data()?.relevance_reasons));
}
