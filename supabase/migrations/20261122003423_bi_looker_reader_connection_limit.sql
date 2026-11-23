-- Looker Studio abre varias conexoes em paralelo; o limite de 5 foi insuficiente (erro 53300 no pooler).
-- JA APLICADA no banco com a versao 20261122003423; este arquivo apenas versiona no repositorio.
alter role looker_reader connection limit 15;
