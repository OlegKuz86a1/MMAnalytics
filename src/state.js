export const state = {
  currentPage: 'login',
  currentRole: 'startup',
  currentUser: null,
  selectedProject: null,
  activeTab: 'documents',
  notifications: [],
  uploadedDocuments: [],
  /** Переключатель ТЗ1: есть зарегистрированное юрлицо */
  hasLegalEntity: false,
  showFeedbackModal: false,
  feedbackText: '',
  /** Модалка пояснения к согласию на ИИ (страница входа, роль стартап) */
  showAiConsentModal: false,
};
