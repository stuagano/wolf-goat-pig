import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PostRoundForm from "../PostRoundForm";

const mockUsePlayerProfile = vi.fn();
const mockPostMyRound = vi.fn();

vi.mock("../../../hooks/usePlayerProfile", () => ({
  usePlayerProfile: () => mockUsePlayerProfile(),
}));
vi.mock("../../../hooks/useLegacyPlayers", () => ({
  useLegacyPlayers: () => ({
    players: ["Admin Name", "A Player", "B Player", "C Player"],
    loading: false,
    error: null,
  }),
}));
vi.mock("../../../hooks/useAccessToken", () => ({
  useAccessToken: () => ({
    getToken: vi.fn(),
    reauthenticate: vi.fn(),
    isRecoverableAuthError: () => false,
  }),
}));
vi.mock("../../../services/rounds", () => ({
  postMyRound: (...args) => mockPostMyRound(...args),
}));

const profileHook = (profile) => ({
  profile,
  loading: false,
  error: null,
  updateLegacyName: vi.fn(),
  isAdmin: profile ? !!profile.is_admin : null,
});

const renderForm = () =>
  render(
    <MemoryRouter>
      <PostRoundForm />
    </MemoryRouter>,
  );

const toggleLabel = /post on behalf of a group/i;

beforeEach(() => {
  mockUsePlayerProfile.mockReset();
  mockPostMyRound.mockReset();
  mockPostMyRound.mockResolvedValue({ rounds: [], status: "posted" });
});

describe("on-behalf toggle visibility", () => {
  it("shows only when isAdmin is true", () => {
    mockUsePlayerProfile.mockReturnValue(profileHook({ legacy_name: "Admin Name", is_admin: true }));
    const { unmount } = renderForm();
    expect(screen.getByRole("checkbox", { name: toggleLabel })).toBeInTheDocument();
    unmount();

    mockUsePlayerProfile.mockReturnValue(profileHook({ legacy_name: "Admin Name", is_admin: false }));
    const { unmount: unmountMember } = renderForm();
    expect(screen.queryByRole("checkbox", { name: toggleLabel })).not.toBeInTheDocument();
    unmountMember();

    mockUsePlayerProfile.mockReturnValue(profileHook(null)); // profile still loading → isAdmin null
    renderForm();
    expect(screen.queryByRole("checkbox", { name: toggleLabel })).not.toBeInTheDocument();
  });

  it("lists the full roster, including the admin, only when the toggle is on", () => {
    mockUsePlayerProfile.mockReturnValue(profileHook({ legacy_name: "Admin Name", is_admin: true }));
    renderForm();
    const grid = within(screen.getByRole("group", { name: "Group members" }));
    expect(grid.queryByRole("button", { name: "Admin Name" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: toggleLabel }));
    expect(grid.getByRole("button", { name: "Admin Name" })).toBeInTheDocument();
  });
});

describe("submitting", () => {
  it("posts only the selected players with the toggle on, even without a linked name", async () => {
    mockUsePlayerProfile.mockReturnValue(profileHook({ legacy_name: null, is_admin: true }));
    renderForm();

    fireEvent.click(screen.getByRole("checkbox", { name: toggleLabel }));
    const grid = within(screen.getByRole("group", { name: "Group members" }));
    fireEvent.click(grid.getByRole("button", { name: "A Player" }));
    fireEvent.click(grid.getByRole("button", { name: "B Player" }));
    fireEvent.change(screen.getByLabelText(/A Player — quarters/), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText(/B Player — quarters/), { target: { value: "-3" } });

    fireEvent.click(screen.getByRole("button", { name: /post foursome results/i }));

    await waitFor(() => expect(mockPostMyRound).toHaveBeenCalledTimes(1));
    expect(mockPostMyRound.mock.calls[0][1].results).toEqual([
      { member: "A Player", score: 3 },
      { member: "B Player", score: -3 },
    ]);
  });

  it("keeps the you-plus-others payload with the toggle off", async () => {
    mockUsePlayerProfile.mockReturnValue(profileHook({ legacy_name: "Admin Name", is_admin: true }));
    renderForm();

    const grid = within(screen.getByRole("group", { name: "Group members" }));
    fireEvent.click(grid.getByRole("button", { name: "A Player" }));
    fireEvent.change(screen.getByLabelText(/Admin Name — quarters/), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText(/A Player — quarters/), { target: { value: "-2" } });

    fireEvent.click(screen.getByRole("button", { name: /post foursome results/i }));

    await waitFor(() => expect(mockPostMyRound).toHaveBeenCalledTimes(1));
    expect(mockPostMyRound.mock.calls[0][1].results).toEqual([
      { member: "Admin Name", score: 2 },
      { member: "A Player", score: -2 },
    ]);
  });
});
