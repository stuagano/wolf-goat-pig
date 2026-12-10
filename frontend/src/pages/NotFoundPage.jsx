import { Link, Navigate, useLocation } from 'react-router-dom';

/** Old review notifications used /rounds/reconciliation. The route is /round-reconciliation. */
export function LegacyReviewRedirect() {
  const { search } = useLocation();
  return <Navigate to={`/round-reconciliation${search}`} replace />;
}

export default function NotFoundPage() {
  return (
    <main>
      <h1>Page not found</h1>
      <p>That address is not a page in Wolf Goat Pig.</p>
      <Link to="/">Back to the clubhouse</Link>
    </main>
  );
}
