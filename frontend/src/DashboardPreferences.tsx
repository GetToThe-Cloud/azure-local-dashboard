import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Star } from 'lucide-react'
import { api, type ApiError } from './api'

type Favorite = { id: string; name: string }
type SavedView = { name: string; params: Record<string, string> }
type Preferences = {
  revision: string | null
  favorites: Favorite[]
  views: SavedView[]
}

const viewKeys = ['subscription', 'resource_group', 'health', 'search', 'range', 'start', 'end']
const preferenceLimit = 12

function usePreferences(userId: string) {
  const queryClient = useQueryClient()
  const queryKey = ['dashboard-preferences', userId]
  const query = useQuery({
    queryKey,
    queryFn: () => api<Preferences>('/api/preferences'),
  })
  const mutation = useMutation({
    mutationFn: ({ state }: { ownerId: string; state: Preferences }) => api<Preferences>('/api/preferences', {
      method: 'PUT',
      body: JSON.stringify({
        revision: state.revision,
        favorite_cluster_ids: state.favorites.map(({ id }) => id),
        views: state.views,
      }),
    }),
    onSuccess: (state, { ownerId }) => {
      queryClient.setQueryData(['dashboard-preferences', ownerId], state)
    },
    onError: (error, { ownerId }) => {
      if ((error as ApiError).status === 409) {
        void queryClient.invalidateQueries({ queryKey: ['dashboard-preferences', ownerId] })
      }
    },
  })
  return {
    query,
    mutation,
    save: (state: Preferences, onSuccess?: () => void) => mutation.mutate({ ownerId: userId, state }, { onSuccess }),
  }
}

export function FavoriteClusterButton({ userId, cluster }: { userId: string; cluster: Favorite }) {
  const { query, mutation, save } = usePreferences(userId)
  const state = query.data
  const favorites = state?.favorites ?? []
  const favorited = favorites.some(({ id }) => id.toLowerCase() === cluster.id.toLowerCase())
  const limitReached = !favorited && favorites.length >= preferenceLimit
  return (
    <>
      {query.isError ? (
        <button className="button button-secondary" onClick={() => void query.refetch()}>Retry favorites</button>
      ) : (
        <button
          className="button button-secondary"
          aria-pressed={favorited}
          disabled={!state || mutation.isPending || limitReached}
          title={limitReached ? 'Remove a favorite before adding another (limit: 12).' : undefined}
          onClick={() => {
            if (!state) return
            const updated = favorited
              ? favorites.filter(({ id }) => id.toLowerCase() !== cluster.id.toLowerCase())
              : [...favorites, cluster]
            save({ ...state, favorites: updated })
          }}
        ><Star size={14} /> {favorited ? 'Remove favorite' : 'Add to favorites'}</button>
      )}
      {(query.error || mutation.error) && <small role="alert">{(query.error || mutation.error)?.message}</small>}
    </>
  )
}

export function PersonalDashboard({ userId, url, onNavigate }: {
  userId: string
  url: URL
  onNavigate: (path: string) => void
}) {
  const { query, mutation, save } = usePreferences(userId)
  const [name, setName] = useState('')
  const state = query.data
  const existingName = state?.views.some((view) => view.name.toLowerCase() === name.trim().toLowerCase())
  const limitReached = (state?.views.length ?? 0) >= preferenceLimit
  return (
    <section className="detail-panel preferences-panel">
      <div className="panel-title-row">
        <div><h2>My dashboard</h2><p>Favorites and saved views are private to your account.</p></div>
      </div>
      {(query.error || mutation.error) && <p role="alert">{(query.error || mutation.error)?.message}</p>}
      {query.isPending && <p role="status">Loading preferences…</p>}
      {query.isError && <button className="button button-secondary" onClick={() => void query.refetch()}>Retry preferences</button>}
      {state && (
        <div className="preference-columns">
          <div>
            <h3>Favorite clusters</h3>
            {state.favorites.length === 0 && <p>Open a cluster and choose Add to favorites.</p>}
            <ul className="preference-list">
              {state.favorites.map((cluster) => (
                <li key={cluster.id}>
                  <button className="text-button" onClick={() => onNavigate(`/clusters/${encodeURIComponent(cluster.id)}`)}>{cluster.name}</button>
                  <button className="button button-secondary" disabled={mutation.isPending}
                    aria-label={`Remove ${cluster.name} from favorites`}
                    onClick={() => save({ ...state, favorites: state.favorites.filter(({ id }) => id !== cluster.id) })}
                  >Remove</button>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>Saved views</h3>
            <form className="detail-actions preference-form" onSubmit={(event) => {
              event.preventDefault()
              if (!name.trim() || existingName || limitReached || mutation.isPending) return
              const params: Record<string, string> = { range: url.searchParams.get('range') || '24h' }
              for (const key of viewKeys) {
                if ((key === 'start' || key === 'end') && params.range !== 'custom') continue
                const value = url.searchParams.get(key)
                if (value) params[key] = value
              }
              save({ ...state, views: [...state.views, { name: name.trim(), params }] }, () => setName(''))
            }}>
              <input aria-label="Saved view name" value={name} maxLength={60} placeholder="Name this view" onChange={(event) => setName(event.target.value)} />
              <button className="button button-primary" disabled={!name.trim() || existingName || limitReached || mutation.isPending}>Save current view</button>
            </form>
            {existingName && <p>A saved view already has this name.</p>}
            {limitReached && <p>Remove a saved view before adding another (limit: 12).</p>}
            <ul className="preference-list">
              {state.views.map((view) => (
                <li key={view.name}>
                  <button className="text-button"
                    onClick={() => onNavigate(`/?${new URLSearchParams(view.params)}`)}
                  >{view.name}</button>
                  <button className="button button-secondary" disabled={mutation.isPending}
                    aria-label={`Remove saved view ${view.name}`}
                    onClick={() => save({ ...state, views: state.views.filter(({ name }) => name !== view.name) })}
                  >Remove</button>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </section>
  )
}
