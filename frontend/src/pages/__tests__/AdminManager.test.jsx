import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import AdminManager from '../admin/AdminManager';

const request = vi.fn();
vi.mock('../../hooks/useAuthenticatedFetch', () => ({ useAuthenticatedFetch: () => request }));
vi.mock('../../hooks/usePlayerProfile', () => ({ usePlayerProfile: () => ({ profile: { id: 9 }, isSuperAdmin: true }) }));
vi.mock('../../components/ui', () => ({ Card: ({ children }) => <div>{children}</div> }));

const ok = data => ({ ok: true, json: async () => data });
const jeff = { id: 2, name: 'Jeff Green', legacy_name: 'Jeff Green', email: 'j@example.com', auth0_id: 'auth0|j', is_admin: true, admin_granted_by: 'env@example.com', admin_granted_at: '2026-10-08T10:00:00' };
const pat = { id: 8, name: 'Pat Lee', legacy_name: 'Pat Lee', email: 'p@example.com', auth0_id: 'auth0|p', is_commissioner: true, commissioner_granted_by: 'env@example.com', commissioner_granted_at: '2026-12-20T10:00:00' };
const emptyCommissioners = { profile_commissioners: [] };

beforeEach(() => { request.mockReset(); vi.spyOn(window, 'confirm').mockReturnValue(true); });

test('shows env admins as locked and flagged profiles with who granted them', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: ['env@example.com'], profile_admins: [jeff] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  render(<AdminManager />);
  expect(await screen.findByText('env@example.com')).toBeInTheDocument();
  expect(screen.getByText(/Set in deployment config/)).toBeInTheDocument();
  expect(screen.getByText(/granted by env@example.com/)).toBeInTheDocument();
});

test('remove calls DELETE for that profile', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [jeff] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  render(<AdminManager />);
  request.mockResolvedValueOnce(ok({ ...jeff, is_admin: false }));
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove admin Jeff Green' }));
  await screen.findByText(/Removed admin/);
  expect(request.mock.calls[2][0]).toMatch(/\/players\/admin\/admins\/2$/);
  expect(request.mock.calls[2][1]).toEqual({ method: 'DELETE' });
});

test('search offers Make admin only for linked profiles', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  render(<AdminManager />);
  request.mockResolvedValueOnce(ok({ players: [
    { id: 5, name: 'Linked Player', email: 'l@example.com', auth0_id: 'auth0|l' },
    { id: 6, name: 'Never Signed In', email: null, auth0_id: null },
  ] }));
  fireEvent.change(await screen.findByLabelText('Find a player'), { target: { value: 'pla' } });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  expect(await screen.findByRole('button', { name: 'Make admin Linked Player' })).toBeInTheDocument();
  expect(screen.getByText('Needs to sign in first')).toBeInTheDocument();
  request.mockResolvedValueOnce(ok({ id: 5, name: 'Linked Player', is_admin: true, admin_granted_by: 'me@example.com', admin_granted_at: 'now' }));
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [{ id: 5, name: 'Linked Player', is_admin: true }] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  fireEvent.click(screen.getByRole('button', { name: 'Make admin Linked Player' }));
  await screen.findByText(/Linked Player is now an admin/);
  expect(request.mock.calls[3][1]).toEqual({ method: 'POST' });
});

test('lists commissioners and who granted them', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok({ profile_commissioners: [pat] }));
  render(<AdminManager />);
  expect(await screen.findByText('Pat Lee')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Commissioners' })).toBeInTheDocument();
  expect(screen.getByText(/granted by env@example.com on 2026-12-20/)).toBeInTheDocument();
});

test('remove commissioner calls DELETE for that profile', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok({ profile_commissioners: [pat] }));
  render(<AdminManager />);
  request.mockResolvedValueOnce(ok({ ...pat, is_commissioner: false }));
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove commissioner Pat Lee' }));
  await screen.findByText(/Removed commissioner/);
  expect(request.mock.calls[2][0]).toMatch(/\/players\/admin\/commissioners\/8$/);
  expect(request.mock.calls[2][1]).toEqual({ method: 'DELETE' });
});

test('search can grant commissioner for a linked profile', async () => {
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok(emptyCommissioners));
  render(<AdminManager />);
  request.mockResolvedValueOnce(ok({ players: [
    { id: 5, name: 'Linked Player', email: 'l@example.com', auth0_id: 'auth0|l' },
  ] }));
  fireEvent.change(await screen.findByLabelText('Find a player'), { target: { value: 'pla' } });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  request.mockResolvedValueOnce(ok({ id: 5, name: 'Linked Player', is_commissioner: true, commissioner_granted_by: 'me@example.com', commissioner_granted_at: 'now' }));
  request.mockResolvedValueOnce(ok({ env_admins: [], profile_admins: [] }));
  request.mockResolvedValueOnce(ok({ profile_commissioners: [{ id: 5, name: 'Linked Player', is_commissioner: true }] }));
  fireEvent.click(await screen.findByRole('button', { name: 'Make commissioner Linked Player' }));
  await screen.findByText(/Linked Player is now a commissioner/);
  expect(request.mock.calls[3][0]).toMatch(/\/players\/admin\/commissioners\/5$/);
  expect(request.mock.calls[3][1]).toEqual({ method: 'POST' });
});
