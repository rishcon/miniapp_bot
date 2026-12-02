import { createRoot } from 'react-dom/client';
import 'flag-icons/css/flag-icons.min.css';
import App from './App.tsx';
import '@fontsource-variable/manrope/wght.css';
import './index.css';

createRoot(document.getElementById('root')!).render(<App />);
