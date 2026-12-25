export { refreshOnReturn } from './refresh-on-return';
export { LeadQueue } from './lead-queue';
export type { LeadQueueProps, LeadQueueSourceState, LeadQueueState } from './lead-queue';
export { LeadQueueHost } from './lead-queue-host';
export type { LeadQueueAccess, LeadQueueClient } from './lead-queue-host';
export { LeadQueueSessionHost } from './lead-queue-session';
export type { LeadQueueSessionClient } from './lead-queue-session';
export type { LeadQueueReceipt, LeadQueueScope } from './lead-queue-host';
export type {
  DirectoryAffiliation, DirectoryDetailState, DirectoryKind, DirectoryListState, DirectoryRecord,
} from './directory';
export { ObligationDesk, deskCountText } from './desk';
export type {
  DeskCommand, DeskCount, DeskFilter, DeskGate, DeskPerson, DeskQueueState, DeskRow, DeskTab, DeskTabContent, DeskView, DeskWork,
  ObligationDeskProps,
} from './desk';
export { SalesConvert, SalesDeal, SalesDealTab, SalesLeads, SalesPipeline, SalesStageMove, salesDealLine } from './sales';
export { SalesCommandReview } from './sales-command-review';
export type { SalesCommandReviewProps, SalesCommandReviewState, SalesReviewFacts, SalesReviewOperation } from './sales-command-review';
export type {
  SalesBoard, SalesBoardState, SalesClient, SalesConvertProps, SalesConvertState, SalesDealCard, SalesDealDetail, SalesDealProps,
  SalesDealState, SalesDealTabProps, SalesFilter, SalesGrant, SalesLeadCard, SalesLeadDetail, SalesLeadListState,
  SalesLeadRecordState, SalesLeadStatus, SalesLeadsProps, SalesMoveState, SalesOutcome, SalesPipelineProps, SalesStage,
  SalesStageEvent, SalesStageMoveProps, SalesText,
} from './sales';
export { ReplyReview, receiptOutcome } from './reply-review';
export type {
  ReceiptOutcome, ReplyReviewProps, ReplyReviewState, ReviewedDraft, SelectedConfirmation, SelectedReceipt, SelectedReceiptProvider,
  SelectedReview, SendIntentState,
} from './reply-review';
export { ReplyReviewSession } from './reply-review-session';
export type { ReplyReviewClient, ReplyReviewScope, ReplyReviewSessionProps } from './reply-review-session';
export { MailBody } from './mail';
export { mailParts } from './mail-text';
export type { MailPart } from './mail-text';
export { MailDesk, mailCountText } from './v2/mail-desk';
export { ProjectPicker, ProjectRow } from './v2/projects';
export type {
  MailAttachment, MailAttachmentStatus, MailConversation, MailConversationState, MailDelivery, MailDeskProps, MailListState, MailMessage, MailClient, MailPerson, MailQueue, MailRow, MailSection, MailWorkList,
} from './v2/mail-desk';
export { SplitView, Pane, PaneScroll } from './v2/columns';
export type { SplitViewProps, PaneProps } from './v2/columns';
export { V2Shell, V2Window, Monogram, initialsOf, queueLabel, sectionLabel, defaultV2Labels, V2LabelsProvider, useV2Labels, PhoneBack } from './v2/shell';
// Building blocks for a section a deployment ships itself: its pages look like ours without a copy.
export { RowButton, LineButton, LinkButton, Segmented, stagePathRef } from './v2/controls';
export type { V2Labels, V2LabelsInput } from './v2/shell';
export type { V2Layout, V2PhoneView, V2Section, V2ShellProps } from './v2/shell';
export { CallsDesk, callQueueLabel } from './v2/calls-desk';
export { NewCallDialog } from './v2/new-call';
export type { NewCallPeople, NewCallPerson } from './v2/new-call';
export type {
  CallDetail, CallDetailState, CallListState, CallQueue, CallRow, CallSeat, CallState, CallStep, CallsDeskProps, TranscriptLine,
} from './v2/calls-desk';
export { PeopleBook } from './v2/people';
export type { MergePreview, MergeReviewState, PeopleBookProps, PeopleListState, PeopleRow, PersonDetail, PersonDetailState } from './v2/people';
export { SalesDesk, pipelineForecast, expectedText, canHideClosed } from './v2/sales';
export { WhenPicker, parseWhen, dayText } from './v2/when';
export { MorningBrief } from './v2/brief';
export { ChoicesPane, SchemaChangesPane, StagesPane } from './v2/schema-view';
export type { SchemaBrand, SchemaChange, SchemaChoice, SchemaField, SchemaPipeline, SchemaSource, SchemaStage, SchemaState } from './v2/schema-view';
export type { BriefItem, BriefKey, BriefPosition, BriefSection, MorningBriefProps, MorningBriefState } from './v2/brief';
export type { WhenChoice, WhenPickerProps } from './v2/when';
export { SalesTable } from './v2/sales-table';
export type { SalesTableProps, SalesTableRow, SalesTableState } from './v2/sales-table';
export type { DealDetail, DealDetailState, DealMove, DealMoveState, DealPause, HistoryEntry, HistoryUndoState, DealListState, DealRow, DealStageGroup, PipelineForecast, SalesDeskProps } from './v2/sales';
export { WorkspaceSidebar, workspaceNavIcons } from './v2/workspace-sidebar';
export { ProjectSwitcher, type ProjectSwitcherModel } from './v2/project-switcher';
export type { WorkspaceSidebarGroup, WorkspaceSidebarItem, WorkspaceSidebarModel, WorkspaceSidebarProps } from './v2/workspace-sidebar';
export { SettingsDesk } from './v2/settings';
export type { MailboxSettings, MailboxState, MailRoutes, SendingSettings, SettingsDeskProps, SettingsPane, TeamMember } from './v2/settings';
export { LeadsDesk, dealCountText, leadStatusLabel, defaultLeadStatuses, foldLeads } from './v2/leads';
export type {
  HeldCompare, HeldDecision, LeadHeld, LeadConvert, LeadConvertPlan, LeadConvertState, LeadDetail, LeadDetailState, LeadFilter, LeadListState, LeadMark, LeadRow, LeadStatus, LeadStatusOption, LeadStatusTone, LeadsDeskProps, SalesView,
} from './v2/leads';
export { CommandMenu } from './v2/command';
export type { CommandItem, CommandMenuProps } from './v2/command';
export type { ChannelEdit } from './v2/contact-channels';
export type { NotesState } from './v2/notes';
