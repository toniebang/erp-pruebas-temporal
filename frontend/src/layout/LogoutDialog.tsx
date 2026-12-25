import { useTranslation } from 'react-i18next';
import { Dialog, DialogActions } from '../components/Dialog';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';

export function LogoutDialog({ cancel, confirm }: { cancel: () => void; confirm: () => void }) {
  const { t } = useTranslation();
  return (
    <Dialog icon="logout" title={t('nav.logoutQuestion')} onClose={cancel}>
      <p>{t('nav.logoutHint')}</p>
      <DialogActions>
        <Button data-autofocus="" onClick={cancel}>
          {t('common.cancel')}
        </Button>
        <Button variant="primary" onClick={confirm}>
          <Icon name="logout" size={16} />
          {t('nav.confirmLogout')}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
