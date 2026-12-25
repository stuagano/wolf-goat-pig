import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import ErrorBoundary, { AppErrorFallback, GameErrorFallback } from '../ErrorBoundary';

function Boom({ shouldThrow }) {
  if (shouldThrow) {
    throw new Error('boom');
  }
  return <div>recovered</div>;
}

describe('ErrorBoundary', () => {
  let consoleError;

  beforeEach(() => {
    consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    consoleError.mockRestore();
  });

  it('shows the app-level fallback and Try Again resets', () => {
    const { rerender } = render(
      <ErrorBoundary FallbackComponent={AppErrorFallback}>
        <Boom shouldThrow />
      </ErrorBoundary>
    );

    expect(screen.getByText('An unexpected error occurred. Please try again.')).toBeInTheDocument();

    rerender(
      <ErrorBoundary FallbackComponent={AppErrorFallback}>
        <Boom shouldThrow={false} />
      </ErrorBoundary>
    );
    fireEvent.click(screen.getByRole('button', { name: 'Try Again' }));

    expect(screen.getByText('recovered')).toBeInTheDocument();
  });

  it('shows GameErrorFallback and Try Again resets', () => {
    const { rerender } = render(
      <ErrorBoundary FallbackComponent={GameErrorFallback}>
        <Boom shouldThrow />
      </ErrorBoundary>
    );

    expect(screen.getByText('Game Error')).toBeInTheDocument();

    rerender(
      <ErrorBoundary FallbackComponent={GameErrorFallback}>
        <Boom shouldThrow={false} />
      </ErrorBoundary>
    );
    fireEvent.click(screen.getByRole('button', { name: 'Try Again' }));

    expect(screen.getByText('recovered')).toBeInTheDocument();
  });
});
