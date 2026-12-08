import ReactMarkdown from 'react-markdown'
import ARCHITECTURE from '../../ARCHITECTURE.md?raw'
import CHANGELOG from '../../CHANGELOG.md?raw'
import DEPLOYMENT from '../../DEPLOYMENT.md?raw'
import './App.css'

export default function DocumentationPage({ path }: { path: string }) {
  const document = path.endsWith('changelog')
    ? { title: 'Changelog', content: CHANGELOG }
    : path.endsWith('architecture')
      ? { title: 'Architecture', content: ARCHITECTURE }
      : { title: 'Deployment guide', content: DEPLOYMENT }

  return (
    <article className="detail-panel markdown-page">
      <div className="eyebrow">DOCUMENTATION · REPOSITORY MARKDOWN</div>
      <h1>{document.title}</h1>
      <ReactMarkdown>{document.content}</ReactMarkdown>
    </article>
  )
}
