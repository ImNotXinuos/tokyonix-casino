import React, { useEffect } from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';

function BootReady() {
  useEffect(() => {
    // Hide the native HTML boot screen only after React has committed a real render.
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const panel = document.getElementById('boot-status');
        if (panel) panel.style.display = 'none';
      });
    });
  }, []);
  return null;
}

class StartupErrorBoundary extends React.Component<{children:React.ReactNode},{error:string}> {
  state = { error: '' };
  static getDerivedStateFromError(error: unknown) {
    return { error: error instanceof Error ? (error.stack || error.message) : String(error) };
  }
  componentDidCatch(error: unknown) {
    const message = error instanceof Error ? (error.stack || error.message) : String(error);
    (window as any).__tokyonixBootError?.(message);
  }
  render() {
    if (this.state.error) {
      return <div style={{position:'fixed',inset:0,zIndex:999999,background:'#090a12',color:'#fff',padding:24,boxSizing:'border-box',fontFamily:'Arial,sans-serif',overflow:'auto'}}>
        <h2>TOKYONIX не смог запуститься</h2>
        <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',fontSize:12,opacity:.8}}>{this.state.error}</pre>
        <p style={{fontSize:12,opacity:.6}}>Сделай скриншот этого экрана и отправь его.</p>
      </div>;
    }
    return this.props.children;
  }
}

const rootElement = document.getElementById('root');
if (!rootElement) {
  (window as any).__tokyonixBootError?.('На странице отсутствует элемент #root');
} else {
  ReactDOM.createRoot(rootElement).render(
    <React.StrictMode>
      <StartupErrorBoundary>
        <><App /><BootReady /></>
      </StartupErrorBoundary>
    </React.StrictMode>
  );
}
