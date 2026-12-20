import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Navigation from '../Navigation';
import { ThemeProvider } from '../../../theme/Provider';

vi.mock('@auth0/auth0-react', () => ({
  useAuth0: () => ({
    isAuthenticated: true,
    user: { email: 'commish@example.com', name: 'Commish' },
    loginWithRedirect: vi.fn(),
    logout: vi.fn(),
  }),
}));

vi.mock('../../../hooks/usePlayerProfile', () => ({
  usePlayerProfile: () => ({
    isAdmin: false,
    isCommissioner: true,
    profile: { id: 1, name: 'Commish', role: 'commissioner', is_admin: false, is_commissioner: true },
  }),
}));

vi.mock('../../../hooks/useFeatureFlags', () => ({ useFeatureFlags: () => ({}) }));
vi.mock('../NotificationBell', () => ({ default: () => null }));

test('a commissioner does not see the Admin link', () => {
  render(
    <MemoryRouter>
      <ThemeProvider>
        <Navigation />
      </ThemeProvider>
    </MemoryRouter>,
  );
  expect(screen.queryByText('🔧 Admin')).not.toBeInTheDocument();
  expect(screen.queryByText('Admin')).not.toBeInTheDocument();
});
