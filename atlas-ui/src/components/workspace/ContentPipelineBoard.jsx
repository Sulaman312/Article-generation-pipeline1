import DeleteWorkspaceButton from "../shared/DeleteWorkspaceButton";
import ManualArticleForm from "./ManualArticleForm";
import KeywordRegistryPanel from "./KeywordRegistryPanel";
import PageHeader from "../shared/PageHeader";
import "./ContentPipelineBoard.css";

export default function ContentPipelineBoard({
  client,
  onOpenRun,
  onClientDeleted,
}) {
  return (
    <div className="page cpb-page">
      <PageHeader
        title="New article"
        subtitle="Start a new article run, or refresh a published piece with pasted markdown and Search Console queries."
        actions={
          onClientDeleted ? (
            <DeleteWorkspaceButton
              client={client}
              onDeleted={onClientDeleted}
            />
          ) : null
        }
      />

      <section className="cpb-section" aria-label="New article">
        <ManualArticleForm client={client} onOpenRun={onOpenRun} />
      </section>

      <KeywordRegistryPanel client={client} />
    </div>
  );
}
