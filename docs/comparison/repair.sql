alter policy "see the invoices of one's company" on public.invoices using (company_id in (select private.my_companies('{manager,staff}')));
alter table public.refunds enable row level security;
alter policy "managers see what was done" on public.activity using (company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null);
alter policy "managers remove documents" on storage.objects using (bucket_id = 'documents' and (select private.assistant()) is null and (storage.foldername(name))[1] in (select c::text from private.my_companies('{manager}') c));
