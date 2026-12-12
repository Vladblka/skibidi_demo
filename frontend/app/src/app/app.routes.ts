import { Routes } from '@angular/router';
import { LandingComponent } from './components/landing-component/landing-component';
import { App } from './app';
import { AuthComponent } from './components/auth-component/auth-component';
import { FeedComponent } from './components/feed-component/feed-component';

export const routes: Routes = [
  { path: '', component: LandingComponent },
  { path: 'auth', component: AuthComponent },
  { path: 'feed', component: FeedComponent },
  { path: '**', redirectTo: '', pathMatch: 'full' },
];
