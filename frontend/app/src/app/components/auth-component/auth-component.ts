import { Component, inject, signal } from '@angular/core';
import {
  AbstractControl,
  FormBuilder,
  ReactiveFormsModule,
  ValidationErrors,
  ValidatorFn,
  Validators,
} from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import {
  AuthService,
  CompanyProfilePayload,
  ReferenceData,
  ReferenceItem,
} from '../../shared/auth/auth-service';
import { REFERENCE_FALLBACK } from '../../shared/auth/reference-fallback';

type Mode = 'login' | 'register';

/** Необязательное числовое поле с диапазоном; пустое значение допустимо. */
function optionalNumber(min: number, max: number): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const raw = `${control.value ?? ''}`.trim().replace(/\s/g, '').replace(',', '.');
    if (!raw) {
      return null;
    }
    const value = Number(raw);
    return Number.isFinite(value) && value >= min && value <= max
      ? null
      : { optionalNumber: { min, max } };
  };
}

function revenueValue(raw: string): number | null {
  const normalized = `${raw ?? ''}`.trim().replace(/\s/g, '').replace(',', '.');
  if (!normalized) {
    return null;
  }
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}

@Component({
  selector: 'app-auth-component',
  imports: [RouterLink, ReactiveFormsModule],
  templateUrl: './auth-component.html',
  styleUrl: './auth-component.scss',
})
export class AuthComponent {
  private auth = inject(AuthService);
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  private fb = inject(FormBuilder);

  readonly mode = signal<Mode>(
    this.route.snapshot.queryParamMap.get('mode') === 'register' ? 'register' : 'login'
  );
  readonly loading = signal(false);
  readonly error = signal('');
  /**
   * Справочник для селектов. Стартуем со вшитого снимка, чтобы поля были доступны
   * сразу и регистрация не зависела от сети; ответ API его уточняет.
   */
  readonly reference = signal<ReferenceData>(REFERENCE_FALLBACK);

  get roles(): ReferenceItem[] {
    return this.reference().roles;
  }

  readonly loginForm = this.fb.nonNullable.group({
    username: ['', [Validators.required]],
    password: ['', [Validators.required]],
  });

  readonly registerForm = this.fb.nonNullable.group({
    first_name: ['', [Validators.required, Validators.maxLength(150)]],
    last_name: ['', [Validators.required, Validators.maxLength(150)]],
    username: [
      '',
      [
        Validators.required,
        Validators.minLength(3),
        Validators.maxLength(150),
        Validators.pattern(/^[\w.@+-]+$/),
      ],
    ],
    password: ['', [Validators.required, Validators.minLength(8)]],
    role: ['cfo', [Validators.required]],
    company: this.fb.nonNullable.group({
      name: ['', [Validators.required, Validators.minLength(2), Validators.maxLength(200)]],
      industry: ['', [Validators.required]],
      org_type: ['ooo', [Validators.required]],
      region: ['', [Validators.required]],
      city: ['', [Validators.maxLength(128)]],
      revenue_company: ['', [optionalNumber(0, 1e15)]],
    }),
  });

  constructor() {
    this.auth
      .getReference()
      .subscribe({
        next: (reference) => this.reference.set(reference),
        // Справочник в бандле уже есть: недоступность API не блокирует регистрацию,
        // только оставляет подписи чуть менее свежими.
        error: () => console.warn('[auth] /api/auth/reference недоступен, использую вшитый снимок'),
      });
  }

  setMode(mode: Mode): void {
    this.mode.set(mode);
    this.error.set('');
  }

  submitLogin(): void {
    this.error.set('');
    this.loginForm.markAllAsTouched();
    if (this.loginForm.invalid) {
      return;
    }

    const { username, password } = this.loginForm.getRawValue();
    this.loading.set(true);
    this.auth.login(username.trim(), password).subscribe({
      next: () => this.router.navigate(['/feed']),
      error: (err) => {
        this.loading.set(false);
        this.error.set(this.errorText(err, 'Неверный логин или пароль.'));
      },
    });
  }

  submitRegister(): void {
    this.error.set('');
    this.registerForm.markAllAsTouched();
    if (this.registerForm.invalid) {
      this.error.set('Проверьте обязательные поля и корректность значений.');
      return;
    }

    const value = this.registerForm.getRawValue();
    const company = value.company;

    const payload: CompanyProfilePayload = {
      name: company.name.trim(),
      industry: company.industry,
      org_type: company.org_type,
      region: company.region,
      city: company.city.trim(),
      revenue_company: revenueValue(company.revenue_company),
    };

    this.loading.set(true);
    this.auth
      .register({
        username: value.username.trim(),
        password: value.password,
        first_name: value.first_name.trim(),
        last_name: value.last_name.trim(),
        role: value.role,
        company: payload,
      })
      .subscribe({
        next: () => this.router.navigate(['/feed']),
        error: (err) => {
          this.loading.set(false);
          this.error.set(this.errorText(err, 'Не удалось создать аккаунт.'));
        },
      });
  }

  private errorText(err: unknown, fallback: string): string {
    const detail = (err as { error?: { detail?: unknown } })?.error?.detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length) {
      const first = detail[0] as { msg?: string; loc?: unknown[] } | string;
      if (typeof first === 'string' && first) {
        return first;
      }
      if (typeof first !== 'string' && first.msg) {
        const loc = Array.isArray(first.loc) ? first.loc.filter((p) => p !== 'body').join('.') : '';
        return loc ? `${loc}: ${first.msg}` : first.msg;
      }
    }
    return fallback;
  }
}
