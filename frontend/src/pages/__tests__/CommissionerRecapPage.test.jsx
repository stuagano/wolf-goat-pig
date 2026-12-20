import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import CommissionerRecapPage from '../CommissionerRecapPage';

const profileState = vi.hoisted(() => ({
  isCommissioner: true,
  isAdmin: false,
  loading: false,
}));

vi.mock('../../hooks/usePlayerProfile', () => ({
  usePlayerProfile: () => profileState,
}));

vi.mock('../../hooks/useAccessToken', () => ({
  useAccessToken: () => ({ getToken: vi.fn().mockResolvedValue('app-access-token') }),
}));

vi.mock('../../theme/Provider', () => ({
  useTheme: () => ({
    colors: { primary: '#047857', textSecondary: '#6b7280', borderMedium: '#d1d5db', inputBackground: '#fff', textPrimary: '#111' },
    cardStyle: {},
  }),
}));

const preview = {
  week_start: '2026-10-05',
  week_end: '2026-10-12',
  locked: false,
  own_text: 'Nice week.',
  commentary: [
    { author_profile_id: 1, author_name: 'Pat', text: 'Nice week.', mine: true },
    { author_profile_id: 2, author_name: 'Sam', text: 'Great Sunday.', mine: false },
  ],
  highlights: {
    rounds: 2,
    courses: ['Wing Point'],
    players: ['Pat', 'Sam'],
    biggest_round: { player: 'Pat', quarters: 12, course: 'Wing Point' },
    top_earner: null,
    biggest_hole: null,
    stories: [{ author: 'Pat', body: 'Pond, twice.' }],
  },
};

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={['/commissioner/recap/2026-10-05']}>
      <Routes>
        <Route path="/commissioner/recap/:weekStart" element={<CommissionerRecapPage />} />
      </Routes>
    </MemoryRouter>,
  );

beforeEach(() => {
  profileState.isCommissioner = true;
  profileState.isAdmin = false;
  profileState.loading = false;
});

test('commissioner sees preview, counter, and other authors', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => preview });
  renderPage();
  expect(await screen.findByText('Weekly recap commentary')).toBeInTheDocument();
  expect(screen.getByText(/Biggest round: Pat/)).toBeInTheDocument();
  expect(screen.getByText(/Pond, twice/)).toBeInTheDocument();
  expect(screen.getByText(/Sam:/)).toBeInTheDocument();
  expect(screen.getByLabelText('Your commentary')).toHaveValue('Nice week.');
  expect(screen.getByText('10 / 1000')).toBeInTheDocument();
});

test('save puts the commentary for the week', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => preview });
  renderPage();
  const box = await screen.findByLabelText('Your commentary');
  fireEvent.change(box, { target: { value: 'Updated note' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      'http://test-api.com/commissioner/recap/2026-10-05',
      expect.objectContaining({ method: 'PUT' }),
    ),
  );
});

test('locked recap disables editing', async () => {
  fetch.mockResolvedValue({ ok: true, json: async () => ({ ...preview, locked: true }) });
  renderPage();
  expect(await screen.findByText(/Editing is locked/)).toBeInTheDocument();
  expect(screen.getByLabelText('Your commentary')).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Clear' })).toBeDisabled();
});

test('non-commissioner sees a not-authorized message', async () => {
  profileState.isCommissioner = false;
  profileState.isAdmin = false;
  renderPage();
  expect(await screen.findByText('Not authorized')).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});
