import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable, shareReplay, tap } from 'rxjs';

@Injectable({
  providedIn: 'root',
})
export class AuthService {
  private http = inject(HttpClient);
  private apiUrl = '/api';
  private reference$?: Observable<ReferenceData>;

  login(username: string, password: string): Observable<AuthResponse> {
    return this.http
      .post<AuthResponse>(`${this.apiUrl}/auth/login`, {
        username: username,
        password: password,
      })
      .pipe(tap((res) => this.applySession(res)));
  }

  register(payload: RegisterPayload): Observable<AuthResponse> {
    return this.http
      .post<AuthResponse>(`${this.apiUrl}/auth/register`, payload)
      .pipe(tap((res) => this.applySession(res)));
  }

  /** Публичный справочник для формы регистрации; кэшируется на время жизни сервиса. */
  getReference(): Observable<ReferenceData> {
    if (!this.reference$) {
      this.reference$ = this.http
        .get<ReferenceData>(`${this.apiUrl}/auth/reference`)
        .pipe(shareReplay(1));
    }
    return this.reference$;
  }

  setToken(token: string) {
    localStorage.setItem('a_token', token);
  }
  getToken() {
    return localStorage.getItem('a_token');
  }

  private applySession(res: AuthResponse): void {
    this.setToken(res.token);
    this.user = res.user;
  }

  get user(): AuthUser | null {
    const raw = localStorage.getItem('user_data');
    return raw ? JSON.parse(raw) : null;
  }

  set user(value: AuthUser | null) {
    if (value === null) {
      localStorage.removeItem('user_data');
    } else {
      localStorage.setItem('user_data', JSON.stringify(value));
    }
  }
}

export type AuthUser = {
  id: number;
  username: string;
  full_name: string;
  role: string;
  company_id: number;
};

export type AuthResponse = {
  token: string;
  user: AuthUser;
};

export type ReferenceItem = {
  value: string;
  label: string;
};

export type ReferenceData = {
  industries: ReferenceItem[];
  regions: ReferenceItem[];
  org_types: ReferenceItem[];
  workers_bands: ReferenceItem[];
  age_bands: ReferenceItem[];
  products: ReferenceItem[];
  countries: ReferenceItem[];
  cl_types: ReferenceItem[];
  roles: ReferenceItem[];
  role_focus: Record<string, string[]>;
};

export type CompanyProfilePayload = {
  name: string;
  industry: string;
  org_type: string;
  region: string;
  city: string;
  revenue_company: number | null;
};

export type RegisterPayload = {
  username: string;
  password: string;
  first_name: string;
  last_name: string;
  role: string;
  company: CompanyProfilePayload;
};
