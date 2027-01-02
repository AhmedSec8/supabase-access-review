-- The four rules changed on purpose, exactly as tests/test_review.py and docs/sample/before.
alter policy "see the invoices of one's company" on public.invoices using (true);
alter table public.refunds disable row level security;
alter policy "managers see what was done" on public.activity using (company_id in (select private.my_companies('{manager}')));
alter policy "managers remove documents" on storage.objects using (bucket_id = 'documents' and (select private.assistant()) is null and (storage.foldername(name))[1] in (select c::text from private.my_companies('{manager,staff}') c));
