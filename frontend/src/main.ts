import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import './workspace.css'
import './workbench.css'
// Explicit application version also gives production bundles a clean cache
// boundary after the initial Windows JavaScript MIME correction.
createApp(App).provide('appVersion', '0.7.0').mount('#app')
