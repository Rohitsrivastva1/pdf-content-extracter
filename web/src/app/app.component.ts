import { Component } from '@angular/core';
import { MapViewComponent } from './components/map-view/map-view.component';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [MapViewComponent],
  template: `<app-map-view />`,
  styles: [`:host { display: block; height: 100%; }`],
})
export class AppComponent {}
