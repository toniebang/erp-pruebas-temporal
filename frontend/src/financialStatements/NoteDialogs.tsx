import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  DECLARATION,
  NOTE_MAX_LENGTH,
  type NoteDeclaration,
  type NoteText,
  saveNote,
} from '../api/financialStatements';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { TextAreaField } from '../components/TextAreaField';
import { queryKeys } from '../data/queryKeys';
import { declarationAction, type PendingItem } from './declaration';
import styles from './FinancialStatements.module.css';

export interface NoteDraft {
  section: string;
  title: string;
  /** Como estaba al abrir: su versión es la que comprueba el servidor. */
  saved: NoteText;
  /** Líneas con una variación importante, para tenerlas a la vista al escribir. */
  notable: string[];
}

function useSaveNote(fiscalYearId: string, section: string, saved: NoteText, close: () => void) {
  const { client } = useServices();
  const company = useCompany();
  const cache = useQueryClient();
  const refresh = () => cache.invalidateQueries({ queryKey: queryKeys.statements(company.id) });
  const mutation = useMutation({
    mutationFn: (input: { text: string; declared: boolean; basis?: string }) =>
      saveNote(client, fiscalYearId, { section, version: saved.version, ...input }),
    retry: false,
    gcTime: 0,
    // La ficha R4 depende de lo escrito: se vuelve a pedir antes de cerrar.
    onSuccess: async () => {
      await refresh();
      close();
    },
    onError: (error) => {
      if (conflictOf(error)) void refresh();
    },
  });
  return { mutation, stale: conflictOf(mutation.error) };
}

/** Lo que ha cambiado mientras tanto: el texto (otra persona) o las cifras declaradas. */
function conflictOf(error: unknown): 'version_conflict' | 'figures_changed' | null {
  const code = isApiError(error) && isRecord(error.body) ? error.body['code'] : null;
  return code === 'version_conflict' || code === 'figures_changed' ? code : null;
}

/** Escribe el comentario de una nota o un apartado de la nota 2. */
export function NoteDialog({
  fiscalYearId,
  draft,
  close,
}: {
  fiscalYearId: string;
  draft: NoteDraft;
  close: () => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(draft.saved.text);
  const { mutation, stale } = useSaveNote(fiscalYearId, draft.section, draft.saved, close);
  const blocked = text.trim() === draft.saved.text || mutation.isPending || stale !== null;
  return (
    <Dialog icon="edit" title={draft.title} wide busy={mutation.isPending} onClose={close}>
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          if (!blocked) mutation.mutate({ text: text.trim(), declared: false });
        }}
      >
        {mutation.isError &&
          (stale ? (
            <Notice variant="warning">{t('statements.notes.stale')}</Notice>
          ) : (
            <ApiErrorNotice error={mutation.error} omitFieldErrors={false} />
          ))}
        {draft.notable.length > 0 && (
          <div>
            <p>{t('statements.notes.explain')}</p>
            <ul className={styles.unassigned}>
              {draft.notable.map((label) => (
                <li key={label}>{label}</li>
              ))}
            </ul>
          </div>
        )}
        <TextAreaField
          label={t('statements.notes.text')}
          hint={t('statements.notes.textHint')}
          maxLength={NOTE_MAX_LENGTH}
          value={text}
          // En un conflicto se puede leer y copiar, pero no guardar.
          readOnly={mutation.isPending || stale !== null}
          onChange={(event) => setText(event.target.value)}
        />
        <DialogActions>
          <DialogCancel onClick={close} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={blocked}>
            {t('statements.notes.save')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

/** Declarar la conformidad con el SYSCOHADA, o retirar la declaración. */
export function DeclarationDialog({
  fiscalYearId,
  saved,
  state,
  pending,
  close,
}: {
  fiscalYearId: string;
  saved: NoteText;
  /** Como estaba al abrir: solo se declara lo que se ha visto. */
  state: NoteDeclaration;
  pending: readonly PendingItem[];
  close: () => void;
}) {
  const { t } = useTranslation();
  const { mutation, stale } = useSaveNote(fiscalYearId, DECLARATION, saved, close);
  const action = t(declarationAction(state));
  return (
    <Dialog
      icon="stamp"
      title={action}
      tone={state.valid ? 'warning' : 'primary'}
      busy={mutation.isPending}
      onClose={close}
    >
      <p>{t(state.valid ? 'statements.notes.withdrawHelp' : 'statements.notes.declareHelp')}</p>
      {!state.valid && pending.length > 0 && !stale && (
        <Notice variant="warning">
          <div>
            <p>{t('statements.notes.pendingTitle')}</p>
            <ul className={styles.unassigned}>
              {pending.map(({ key, codes }) => (
                <li key={key}>{t(`statements.notes.pending.${key}`, { codes })}</li>
              ))}
            </ul>
          </div>
        </Notice>
      )}
      {mutation.isError &&
        (stale ? (
          <Notice variant="warning">
            {t(
              stale === 'figures_changed'
                ? 'statements.notes.figuresChanged'
                : 'statements.notes.staleDeclaration',
            )}
          </Notice>
        ) : (
          <ApiErrorNotice error={mutation.error} omitFieldErrors={false} />
        ))}
      <DialogActions>
        <Button onClick={close} disabled={mutation.isPending}>
          {t('common.cancel')}
        </Button>
        <Button
          variant="primary"
          disabled={mutation.isPending || stale !== null}
          onClick={() =>
            mutation.mutate(
              state.valid
                ? { text: '', declared: false }
                : { text: '', declared: true, basis: state.basis },
            )
          }
        >
          {action}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
