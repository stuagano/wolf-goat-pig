import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PostRoundForm from "../PostRoundForm";

const mockPostMyRound = vi.fn();
const mockDownscale = vi.fn();
const mockApiFetch = vi.fn();

vi.mock("../../../hooks/usePlayerProfile", () => ({
  usePlayerProfile: () => ({
    profile: { legacy_name: "Stuart Gano" },
    loading: false,
    error: null,
    updateLegacyName: vi.fn(),
    isAdmin: false,
  }),
}));
vi.mock("../../../hooks/useLegacyPlayers", () => ({
  useLegacyPlayers: () => ({
    players: ["Stuart Gano", "Jeff Smith", "Bob Jones", "Alice Park"],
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
vi.mock("../../../hooks/useFeatureFlags", () => ({
  useFeatureFlags: () => ({ scorecard_scan: true }),
}));
vi.mock("../../../services/rounds", () => ({
  postMyRound: (...args) => mockPostMyRound(...args),
}));
vi.mock("../../../utils/scorecardImage", () => ({
  downscaleToBase64: (...args) => mockDownscale(...args),
  preprocessScorecardImage: async (file) => file,
}));
vi.mock("../../../api/http", () => ({
  apiFetch: (...args) => mockApiFetch(...args),
  readApiError: async () => ({ message: "scan failed" }),
}));

const renderForm = () =>
  render(
    <MemoryRouter>
      <PostRoundForm />
    </MemoryRouter>,
  );

const pickPlayersAndScores = () => {
  fireEvent.click(screen.getByRole("button", { name: "Jeff Smith" }));
  fireEvent.change(screen.getByLabelText("Stuart Gano — quarters won/lost"), {
    target: { value: "3" },
  });
  fireEvent.change(screen.getByLabelText("Jeff Smith — quarters won/lost"), {
    target: { value: "-3" },
  });
};

beforeEach(() => {
  mockPostMyRound.mockReset();
  mockDownscale.mockReset();
  mockApiFetch.mockReset();
  mockPostMyRound.mockResolvedValue({ rounds: [{}, {}], status: "posted" });
  mockDownscale.mockResolvedValue("data:image/jpeg;base64,QUJD");
  mockApiFetch.mockResolvedValue({
    ok: true,
    json: async () => ({
      players: [{ name: "Stuart Gano" }, { name: "Jeff Smith" }],
      running_totals: [
        { player_index: 0, hole: 18, value: 5 },
        { player_index: 1, hole: 18, value: -5 },
      ],
      validation: {
        valid: false,
        bad_holes: { "3": 2 },
        flags: [{ hole: 3, kind: "single_player", message: "Hole 3 looks off" }],
      },
    }),
  });
  URL.createObjectURL = vi.fn(() => "blob:preview");
  URL.revokeObjectURL = vi.fn();
});

describe("optional scorecard photo on post-a-round", () => {
  it("renders an optional photo control", () => {
    renderForm();
    expect(screen.getByText(/snap the scorecard \(optional\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/add a photo of the scorecard/i)).toBeInTheDocument();
  });

  it("shows a thumbnail after attaching and clears it on remove", async () => {
    renderForm();
    const input = screen.getByLabelText(/add a photo of the scorecard/i);
    const file = new File([new Uint8Array([1, 2, 3])], "card.jpg", { type: "image/jpeg" });
    fireEvent.change(input, { target: { files: [file] } });
    expect(await screen.findByAltText(/scorecard preview/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /remove photo/i }));
    expect(screen.queryByAltText(/scorecard preview/i)).not.toBeInTheDocument();
  });

  it("submits without a photo exactly as before", async () => {
    renderForm();
    pickPlayersAndScores();
    fireEvent.click(screen.getByRole("button", { name: /post foursome results/i }));
    await waitFor(() =>
      expect(mockPostMyRound).toHaveBeenCalledWith(
        expect.any(Function),
        expect.not.objectContaining({ image_base64: expect.anything() }),
        expect.any(String),
      ),
    );
    const payload = mockPostMyRound.mock.calls[0][1];
    expect(payload).not.toHaveProperty("image_base64");
  });

  it("includes the downscaled image only when a photo is attached", async () => {
    renderForm();
    pickPlayersAndScores();
    const input = screen.getByLabelText(/add a photo of the scorecard/i);
    const file = new File([new Uint8Array([1, 2, 3])], "card.jpg", { type: "image/jpeg" });
    fireEvent.change(input, { target: { files: [file] } });
    await screen.findByAltText(/scorecard preview/i);
    await waitFor(() => expect(mockDownscale).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: /post foursome results/i }));
    await waitFor(() =>
      expect(mockPostMyRound).toHaveBeenCalledWith(
        expect.any(Function),
        expect.objectContaining({ image_base64: "data:image/jpeg;base64,QUJD" }),
        expect.any(String),
      ),
    );
  });

  it("shows a dismissible scan warning without blocking submit", async () => {
    renderForm();
    pickPlayersAndScores();
    const input = screen.getByLabelText(/add a photo of the scorecard/i);
    const file = new File([new Uint8Array([1, 2, 3])], "card.jpg", { type: "image/jpeg" });
    fireEvent.change(input, { target: { files: [file] } });
    const warning = await screen.findByRole("status");
    expect(warning.textContent).toMatch(/different from the photo/i);
    expect(warning.textContent).toMatch(/hole 3 looks off/i);
    fireEvent.click(screen.getByRole("button", { name: /dismiss/i }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /post foursome results/i }));
    await waitFor(() => expect(mockPostMyRound).toHaveBeenCalled());
  });
});
