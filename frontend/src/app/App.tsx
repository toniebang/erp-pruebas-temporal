import { BrowserRouter } from 'react-router';
import { AuthProvider } from '../auth/AuthProvider';
import { AppRoutes } from './AppRoutes';
import { ServicesProvider } from './services';
import type { Services } from './servicesContext';

export function App({ services }: { services: Services }) {
  return (
    <ServicesProvider services={services}>
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </ServicesProvider>
  );
}
