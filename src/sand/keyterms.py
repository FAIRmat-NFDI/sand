# Terms the live transcript (Deepgram keyterm) is biased towards. Names
# that are said this way and that a general model gets wrong; short ones
# ("Cu", "IPA") would show up where nobody said them. Spelled as the
# sheets write them. The wake words come first, from services/deepgram.py.
KEYTERMS = [
    # the steps, as every sheet names them: heard as "spin coaching",
    # "speed coating", "kneeling"
    'spin coating',
    'spincoating',
    'annealing',
    'evaporation',
    'thermal evaporation',
    'slot-die coating',
    'sputtering',
    'cleaning',
    # materials, precursors
    'perovskite',
    'NiOx',
    'Me-4PACz',
    'PEAI',
    'BCP',
    'PCBM',
    'C60',
    'ITO',
    'FTO',
    'CsI',
    'FAI',
    'MABr',
    'MACl',
    'PbI2',
    'PbBr2',
    # the spoken names: long chemical words a general model rarely knows,
    # and "lead" is easily heard as "led"
    'lead iodide',
    'lead bromide',
    'caesium iodide',
    'formamidinium',
    'methylammonium',
    'phenethylammonium',
    'bathocuproine',
    # layers, said as letters
    'HTL',
    'ETL',
    # solvents, cleaning
    'DMF',
    'DMSO',
    'chlorobenzene',
    'CBZ',
    'EtOH',
    'DI water',
    'Hellmanex',
    # processes
    'UV-ozone',
    'anti-solvent',
    'slot-die',
    'ALD',
    'glovebox',
    # tools
    'Pero2',
    'Pero5',
    'Ossila',
]
