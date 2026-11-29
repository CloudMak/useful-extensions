import { useTranslation } from 'react-i18next';
import { errorDetails, errorMessage } from './errors';

export function ErrorBox({ error }: { error: unknown }) {
  const { t } = useTranslation();
  if (!error) return null;
  const details = errorDetails(error);
  return (
    <div className="alert error" role="alert">
      {errorMessage(error, t)}
      {details.length > 0 && (
        <ul>
          {details.map((d, i) => (
            <li key={i}>{d}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
