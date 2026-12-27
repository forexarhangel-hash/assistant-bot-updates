#!/usr/bin/env python3
"""Релиз 5.3.0: тихая почта, личные правила, разбор, переписки и контроль сроков."""
import argparse
import base64
import hashlib
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

RELEASE = "5.3.0"
OLD_SHA256 = {'app.py': '3bf77a7e123cc0f8e0a362365548db3b8dc7e3d1c3adfbdd4663fb12de8c2420', 'mail_assistant.py': 'bb287ee0127ff8fc857924d407eb346fbbc0eca632702dcf6003e764105ff4ac'}
TARGET_SHA256 = {'app.py': 'e257564215af994d5d718b291b763ae396b2acd1e4813ba54d30ddd3691af2bf', 'mail_assistant.py': '15a55148d2b2eb3278b3a623f8a96ce9ac6d319e442f169171a884ba103e1e37'}
PATCHES_SHA256 = "b4c798da2a2ee31997e60c48df132364d17395cac36a3d5d41e3d28eb22df7f8"
PATCHES_PAYLOAD = (
    'eNrtfe12G8eV4Ku0mfESsCCItOLJBDat0BJtcyJLXopK4iU52BbQEBGBAI0GLCkS90jyZByPPFbsyZzkZNdOnMyZ/TFnz9KyGVGUSZ/jJwBeIS'
    '+wr7D3o6q6qrr6AyQoybKcE5vo7vq6devW/b7XJvz19fL61YmKt3RtotOqwx8TnvinsDyx5jdbyxMlb3li8H8Hu4MvB1uDneFNb/CHwd7wveGt'
    'wab31xu/8QZ7g88H9+DRDW+w7Q1vDDbh1+f4e3miWFpuWx1Wa6tB7ZLo9g/w+d7g7mAL/rs9vDX8wINx4MHw9mDLG3wNz24OPxh8Ndh0d9Votu'
    'uyJ2gGXw92RDOY61fe4K432BzeGP5ysI2DxDrpN2qi+UeDB/DNX2Du94e/gr+2PJjNuzCrXejsxvC2d/7Vk7Hm9U47EO1/Cy138ENexD34+SUM'
    '/d7w3VirpEnvwXTlvFV7+O9X3AO0mGgHl79rW0SddIN3msFluVUA5JswEQD24L6xGOgMfvxlsAtf/FIbJKHTfisItUVuQuttQINND8D4YHgHoA'
    'YA/Fq+gb+34O3W4H7CQjutVudyf112+XtY7S5OE/77AKGGvSEYbyH0aB9u0ssd/P3tRs2Nkqfox/e8V84uVufPvHl+sfrm7MkfH6/OnTm13ObH'
    'Z988Rw+/X31l7rX5M/Lxwtzp+dlX5k/PL75Fr1+o/mR6uS3ezM2em/NmYE4vlKfK08sTstEbs/Onq+fmTp5fwGavn118df5n1E57jZ1NT2tPT8'
    '6ehunMLtCbH9IL7WAd5tyPl6esub85t3Du7JnZ09WF86fnztlTX5j7yfzcT6uvnj19+uxPz78Zez+Olev7JtGgHjS8tU633WxfrPq1XrPTLhQr'
    'EZbgP82GFwbtenUtvFg4+9MzcwvV+VOENL9BQkNIDUj6LiP/M0iM4FQNdpFwbHqER1/AJ1/C8bhTAQzymqH3qt8KA2sY/Kcb9PrdNr8234o3NJ'
    'Fep+5fBSqx3un21IyK0ffdfrsaAlGrw5GvVzvrQdenhYU9vxfgzFt+2KvKVdebF4Owh+cAei157c7lkgUR0TU1h+1tdfx69echdHhucXZxrvrq'
    '/Ok5gOyG+IzA1etB87B8MejBOQveCYyRip7frnura97LiCvTP6wcB1yhZzSEaEWTjDd9ZgbnWXHeEN+ezQz7rR6AMtd2imkT2fXDsAlAavfKtU'
    '670bzY7wb12Brxn173quMpbSMtHztjoGpggHmEM9Mlz+/3OmuAM7WZxW4/KMb7Ca7UgvWeN0f/ATB7fojPEkbsBrVOtw43ULvXXAvkDRLhHbQs'
    'OrGd4fSdQ2wXncJ/GssTL114+Vr/SjUIa/56UOg1e62guPHSsQsvwzJNEDaQRxq+DzfoTsXT2uBM+uHSJO7Bhc6VyZXihvfNPY9ufsn47CBXsE'
    'PMxZfE+FyTrdbh2q+GsJ/teji54h075v3t1IYH/ND2YNc5hY89YFaQZdmqRL2sBWHow7onV2hs61hF3wHiBM13AnFE5Nd4NLfgrL47/HB4S2c0'
    'No2m662r1XYQ1IM6NIzNDab2qcbv0Iqxpx3gXj6E234LD3zFI07rFi5wD4ABg3jE0ACHg4wMznxv+EvqA2ZOHAe2JW5ljxisncF22Rh8JfoTEY'
    'qmqyMGQhjQwU3gnmLBeLEA5/YJEnaNrVbNaVcmmRmvrgPVhPM6WfKmNFApJtpuhMy29u2OxR3rvLDVVDHWSN/a3Me3EntdVCyI35StZjsIy8GV'
    'HgC4sAQ8IzPkn9JlvMkrwAnGxBzi1Hnpu7i2sgdbqUlqe8M78AOXdROlG3xwEyUaj/8DOI2o8z6KODbeb0Nfv2GhyHoh+QBoCy1RMIMxuJ9tNT'
    'sWEPEnTvVrAfF7w3dBpAGxyjsWSZ3ecYDvis67dS6HcBUtmUBaKrhEUwYVdiYk2GIJxZrBJzDSXxAHtGMRfYtnoomiYHGl5BrFkoSUtIoClOwj'
    'DPxubVUN+AcJWzy7JLMd18erBe1e0nD/SvzVXcK4LcRUmPbwQ9E6aPcrq521wGoskLAHSEPSxvJye3mi/PNOs10gbCpGuAkIFTFKAGnCQGrppK'
    '9P8fMA+JmsqdCRgVUbY8HUvOdhNJROHEsRe22GrFQR4/w+hcpHbTTNiXus36DuA07SX3gDo5aKV/xWnzrXvcCHzF/HW5aXtglbtYN3GDDQR7yI'
    'cWn2gjXofq3DDAEiZ8Se40txG/m9nl9bhbX0Qr6Pkob6GECxx0gISHInNiADhdd5ZQmVRq2g7SN0VrxGp+td8ZptT8zKGBQmFs3Mb/utqyC6id'
    'kxDlT769U6yAXpE7SwCg84HnxUSt1yAEiOtBQfRYFKiFeOPYTf8D+UoyMxseZ364Xaqt+rNusgQTHXVq1fMH426zNnOu1ALgQBAliCuply2Ot0'
    'WfYx2sq5xAgKYSiyN0qNh3vQYLxG8lG5ZnS0YRz0L5GHZK2jVOAapEX0U+/6jZ6jIx3j1US+IsZS9EYUF/ik7Yjuo2ZQ9dwN/Hqejj/WCJHWHK'
    'kQcLtpa2RVt3ZaWS2uhlhRaBftDioqcIM0RNNVShf6vV6nHWrbLHe+iseWjh1MADer5K373TAAMbsezCxPvL74xmkY20CsoN7sObpUk9lP947b'
    '+omnGtrMequIVwA7c17yMXwYmudNvJFClgSB1s9KCZa11uzNvDBVNNh6mGpB77jovexNO9kiAZAGAX+LJDLmf2gTrsU62tD5IxKiiCO6hUwCHa'
    'QtXeO+TZac4T/TDbdNMsqHzC4phHvsSKu5a8gfECZL3VDSu2fwRm13ums+HGR9xv4FuDthZ68tTzTXUEPo462OU4usP8ggOow3kiF6u98MRBui'
    'YkhxiD/bgubbTLsAC5nuiL43eVd0CrWRDEedO9qLgY3XQKsWSKgtHZDQ8TDl6qTP2p3UrXVumdZwJbn7MKj1u83e1awhlif++vs//r/tOyk4Yn'
    'WVMmit0wV+DTWS+1pZrPlDuOiBWBMrP0Pq7dGvfQACd1DJJVt8SqLMprzTjesWe7kUBOuJV+Znljy1FWvehkso487Oure5o8zb22Ie9mI95GAf'
    '1FQ+gxN6j8lVzNZpddvzw0t5u90X7/Vb2h24A9Bqy7qkuAToYFY0hsWSvlPR4dFzh4fKIR6US/y34fvDj7Tv1+AsZgxpqva0iyrimmxDE+6QpE'
    'w6KIgpYlAIrgDh8z6/MI5fv13vuOZlaRyMQdI44OITyfraInPusXCE9L7lLUCzgtuj2bhq0etKxNiEVeIlqmTGawP/0w4vFYrFOGCFzdPi2Q9h'
    '2tHlRaqYKqBqF4mAq19DQKXPzauq1Qx73E1B7GlO7ovxUHFv+Bb51ttAArT3TjZsNN6Lrm4iiWgCst14Evx32C60YkrbkYgIe87ASOZ0gHnQx3'
    'IoNn+HykS2Muyihk3eREQDtgdkAcHl3CK6SHpKTRNZ8b75T6ZY3zzw/vpPH+NPg6V0s7d3vnlQVscPhSpcBspVtJylyvNTK9qaAKW6PimuSPD4'
    'HLq4p12Z8BhZEmgpqF67U8U7E+VAVl+h6jfqrgZs/8VO96rqkfhAbI8MmXiJ0p7Za/TG2astVQHkv3eNOp1s1oXlS7Pi8Zs1v1dbrb7jt/oB2v'
    'GgzTUn8y2+hpM0CVy3/qtY3NCaMKSOqCWi/SmRHqPo92cEIbpt0X4bE9ZvPTTaB62K+VqR7P2Q+WRd5BiugWwidOg0Df8KukSTDkEBB5JXu9bq'
    '14PqhU79qmDkhUcEDQztNTag0e2sVQOxAxERNQchIQvOoph6gf9jblehESdfe9ILUbdRc1s2bANwcI9jZtCPNSGYfD/vCjvyl2gHeRc5O/hzD8'
    'jMAzZxArX6kxKCpbeoMOUgwbqNlJ0JF9MIsxPBw9wve47J/Nqm3DQAmQE20b7CdAx5offkGE5eEd0lNTfRbWHo2OT5A3X8yKJeQDcNa9SWNIl/'
    'yYoApspoC47E/sFmRD0TlLAfm3ecdpD9eoyDrWg3pOBCP7VvwYwe5BUaV5b+Sb8wM3oRF62Yw6/jt2lmD+o+dquDpZV92xK7Btt8i8grNfkmGf'
    'yREAL2QklLZjeGKKDNljqKzffalHHNTMoRJ8WA004F9CcknsGg+eWElSeDruIqHy5BFaTPxfvDTcsX2HIbqSL6IZJJloUoeX5ZN4rH+T5bdVHt'
    'zKxd6hHOw0dZJ4Lpbh4Txv/Bk0VcoOEorfUHRyFB88CnU+sBvVGIXtyyZETUab0TtHNZa36HBu1ofXiudkibS65FZCj+UOtasjh5uv61Iup8xz'
    'A9zYTohX7rUn6I/p4mya4821Kv69ROhKtAbNN1HXRtfK5riJ09NfqtVp65uegF4nI2vThcwS9IFfhKXq3f7QL6RA/8+jt+uxaYqsu3+0HfZmbY'
    '9YveFNhUMj01pVikVlDrBXVogr0qwhiNhoQRrwKLODbrdE6b7R5ZhsgSU4yMQjSaqYsR82UDAjSLhiiSGakeWnqZ9U7YJLfcGXxZbgLErhSslj'
    'GPWwAmeqRCG5rCkurkiDdd0Sbk8JHRGy9dsdZCmgNzsc/M2OtY0ddJdxa1dYHBGlvbBzWNpSmWu9S0qMdomxKWoXWFCuFCIcdSZmJLgRNI94bU'
    'aUIbaqwNpg3EsJ5a0VyMxbv4tarEHbwn0uKC7kW62OFHg92IgQa6IKxvJdODkt2DBEMijJolQdn3hO79Af31QVlnfOWtkymxmRidyj2MiYMYM+'
    'GxZ+WwmMitk9hh0CJ9NGE6Ec71hgpOsJ7Vy83earURBPULfu1SgiLRpaZToQVEx1B1W+11bDaFbrObgAjbtLXo/HPrWHTBqfVqtHDN714SpDao'
    'Oy06BuEkh381/djwEYPNbWudfrtnEl8h+8o+qvRJdk+01Rjc4QQZG6ql4mnP+551dbkU1hgNhjJXGsS+eQBipc4N7QmX3/cE8yFkMIotEdoSoQ'
    'yPhLCDcZjZsniSLC86qDfDtWYYElUafR9oMNWFbp/nvX15xnueLjBNMCJnBkkA6CVel6oTg2A66IA72IT9zYe3PXYt9K7R+BuSQm46BWtUXhkq'
    'SWburpkeJMJBW8FusljcgH3/WNM4sMAthPvhvzBGSIXuV4QM2+RjjS4S2ydijt2R8Ue6ApZMlYYRQLpvUdYai7m7LdZGoKoDvQO/4FVYY3Qaja'
    'ArtsjF+K3koJ8yrCfOyynfyEz9vcPjJWrMXogwOrrQ4wKYeTsueTdLjx6LXf3a8GXZQ8dRM341h06dJpiuU9etmOQ7vGP7o9BjfWCpclcgpZgI'
    'ZFikNaaMDinwn2bYaaA6pVfQNOREYoTnkT45pO6k7wNEYI3UTaGX2mIjtTQJAsTq/UA6vXgvifGJv4JVmTEcic2AadLaxT8oZmjEqYVTIx4d07'
    'B/4edwG+MZNTXiSSfZ6olBkqn7NizROgnBy4XnaRwSUyfO4lPSZylmUEHklKaALyoDMtowfDIwSLpiflFMogk4wJFpJme7pNRP6zlsdzq/iPX9'
    'VLOfLLSK0EvVXzzy0hBO4Vz4ktiJptQC/+WmaRLGHHBwn5zadK9yZ7RYxB8hB1TxruG4S5O9Ts9vibOm2T23hIcff6S0vyqWzFJWGV9z/GWovl'
    'XKieFt4zsRAkB2LedsWTHMmi2KZ7pBV6y813fRH03rL0Q/zGiKZjYGc4awE5Ibr/P4EYGnT4RJl10b4W0qsSeRjbX2hl6eKbzTxMBbpJEAnYI7'
    'Z7BUmTZsni4COjL1JBtGDvoZseAtcQWKORL6ZMFHxsZYITQiNYWFvJHpOWbB2G8kSg7Z1YzajpEEB63KJjKkpaBuhbLIDiYX2iKlcYg0EgK6cu'
    '9XvCNpn5mIoknjtownyAuMm4NpwzvbYtz25S8ypcyOCN+pg7A2+RhCnHin3bpKMrjkD6en9KlRNIshNXWDNVSl1as+BWzDoGi9L8JofrcXosRe'
    'oDnbblK1TrvXbOvaLMsS6mBAI0kkiY2QWp2J+BUO3ebgiZB3qeQ62YmjZHpQW70vTUouT3gqJLFmqPM3iEryAYzSF9BFnCTkmIJVkgNhFkOW2b'
    '0wnNqsWT5mDCmRxnXl5bOyZ5WuJcskQi46IQ9XVZ4K6dzNilFbswoH+8iMN23r0XqH7YHmijZTCUA02j34swh1JxsOq1CFJER6UP61TXqhGxUR'
    'IokJhLzBHykOb5dcjG841I+RS0Vs0N8N30evgLu6E4IrnlSL2IzHMHrOXFjD23+98R+GbkmJy1LHyCGPhbf7QfeqpIHPTxX1+eIq0S8umjX1BG'
    'cNkw7M6MGVwu+fehM8ryNm57sO+xAOT+8hQD4ph8jIiWRo1hjWXygmvGy0+uEqndxa5DqZmvvF2Kh8uWQS+pHJYxJyZTzs1artczFGjwYwNiJg'
    'fFfnMnJKeFHhuduh2GGD50jJriHi3xO/fp97i7fYJYWsdEQSL1WKvU07uZ6t/XUcCNoP8tpVUW7yKKGNBVN/KB6vKNK8qSFK2dOOG5KwJ35ITp'
    'dkcyzTn4Xu8sQ/FE5UiFyhqLJ9nf/ERV4nZoDOanF5OTyC32maouv60ulbIiLv8rflI8W/QRCymqHR8i+GMzDqvHcdBz+nKURwHoZSj9yi25La'
    'aA7u8GH5YrfTXy9MF+On5ymKjAVFDDCaBlq5xbfFwj9PMeZa36qXlPbA0Mfkgo/pLpF7/ma6m/gKvs7li+7+WAj5egJL99SdLv75l7CTqecX80'
    'tL12PMs8S+/uhPiSoKeMb7oKmzkhYTM3WkrYNjIyOSI0400JyCbh1CemGat5aXLz+HhGiLXgm//cE99nId3FevaPkUSsYv6HPNI/E6gEA6qfJL'
    'gXc4QBHoWZysASXbHtwT4wqIFYsn6AHAhxos/QP8p7RypOgicJqKRC1fAyWrEBEe6q2iaWUAbdDVr1wQ0UGwdH39PArw3eY6YMhLL0OT5eWJSe'
    'Ngo9hEumhlS8M5YaBGZIdDFBMTkrYQ4YYqvt0VSV9M+Dsban60orGEdezrKOpE9+eR7p9sz1G+ddr2xpxWZbd6rj3bnhz6IDOQLzoDs0SQmcF/'
    'ldSYM/KPoo30OvvdiHkm6rmopNldeIQ7ohw2Kpojs/qCYhk2iBemAHwZ5JFof0Wm3ooAUbBT0RnsoFn+LrEDNs+4PPHXG3/yjjU6tX7ILu23+P'
    'L5QuaRcYTuxxNmqg0RApeMCMQ3O97gd4PflTVVkxi05rcAffwu++rvKNeJL+n4feA1T7Y6/bpruBfx811yp8WII2p/j5EBR0d57gce5c7ZQn/+'
    'b/6Tc4DSFx+Q1Z2vf4yntVre9aa/X5maEqOik8dNDF0iZ3/dizXJdeSbB3rCJ0KHL8WVcQPT7Um4vBjdUbv4OdmhLQcSCRi50k3MwwfHY3iHDQ'
    'owJWtWg68ccL7Q7PZW0Z7E/VFKIY+uPW0+ykRNSZY5tbO+AcenFEBf1APCtN5/4NGJ39af/XCKojK0zHTvMaQYhrExHdNH7OaZuxODVyyuatdh'
    'bigZGFxyYRtzXEbuj7KRL4um8HVKEvEXzfRajDQ8NXkshCU5lt3pRUP1oWlJxKjJaa4AvB+xu7IR/uxI90cKF/Ji2ia4C6+TXcnVSNYNKDNHmW'
    'i0yrEtqOaU5yLypjDP6fBXBEihYIl5HwhdjNoZxS/eizJ90z7ERoeTJ7KBw1D3jfh4mNN/4CFkVIQPYxrbivjECVqVHpx3eosQc1NiEOEu5nqH'
    'Pj+XaeiTDjl6gMXAFt/haKafyBvFtSDnbHcJu9gcCoCiacYnziHsO+LXntgu1YbWsEO3KKcLu4UIxu/QCcoO8aRoBXIdBYL1Ne6iRcvEJLaFW/'
    '4tRif3IECfBZAsUfXpzfT0ZvqW30ySqrNgzl9+nl30gWjznmpM4ezq8smWxNVdIsVQuVmjlHF4MX71xe65hMsqCpF0XqlPr6un19UTcV0l2WES'
    'zVK/t+8RYd1BX4RAl/LJzaa2VkdvyuWJY6z2j0W0SHVTitbM0ZEsiWPHFaGfA0i5KHuWw/VWs1dY86/QHzPTln2DCxAk2GUe89VL36DE/hKVqM'
    '7eOElscmdZak1Xp1oW2cSO01SMrj5lftnEDk2vxYzeMLVPrC93WQrD3O9xRJUbx5amV4quSht60AsOXMXIF2eYSjoK2gEiQIZQcXZXYwopHgRo'
    'A+WaBEr2zX9e4/GXJusAnWabalJMrmzo6Uksm15hHkPy5rrdTrfk/QR1WvS3yyKZYLt25G2WlnFcvzd/qmpZA5wTyVHBwzmBKNHTpjPJk0qJGf'
    'qNQBonqwEusoCGyYdFflzkN46DLvxDvzkxCE4ECJkL+zjKimOj/Hoqwjkik/KFJEU5IwT6OXNGwKX2ae6gI7q49uwKAsQ13Y04C7grH/DMyvsw'
    'TDvxRtPHZKCH4+Z4RBs3UhTc093e32473BR4IyPfSjPznZUHd+yocbDIyQOjwSOMQ3xom267asXdEB4VCuQKxY3H4D5q+GUKG/VOrYqpqKMBo+'
    'TTZpbqkrfqt+stjOUF8lgseTWfFjLTsLNfE30Z3LOdliVkuv7ljXGhljXuyADiJ84CgfDz9Cvw17lsmeUpEBUQXYUdNUhqp5i5O61mxggeHmYc'
    'vcNTImEkt4yUN9p0hIEcglMOoSm1S4cImivlSeas4+SUcj6JgAb3F1pWoMOjuZnzS5RNRknptBbn1NzVG/edhW/t0V8EqeCUkeKZO865xrI2vF'
    'rygDpxWgv4LzloeDNefM+fL2ZjCvdkI8aB8iKoIBzO0HKgFAmZqKrB1qXmYEciBab4F5rnzoVOpyXTysQTyeXDYTGg2YssOUDhS9J9KHsqcnto'
    '5rHsQSnOQkkwTXcfyg608exUrDPmOvVUqzJUy8Gcx0N7k1NLROUXM72XRHRWVrJWd0JXTspKnkwpMymYqWxH8XLKynNbTIPAUv6KWJqMkyNp2E'
    'pWOp+DEFNHiYoxElQjLYZ5+vd3I46STSch90qK/CkAwqk+DCZUVJFEoZERucymyptkKbmD+geuGfa1mVjQ8jLEhonhOKmQxBTBWXeOBhz4POhJ'
    'SpMC2eJo2vdDutEPDwkpkf7hMWf70bAnk9cc+o9ceneNcLo08EVWweegZaOQqRzx4odIx8aoeM+FVzKBZyq3qDJ0ZiHgJTQUc6mjHl07fB1lD6'
    '28nblyds/mWA4gdmjcpSikU5W1dWxSi9O3ml/2uyLxoZnJnQHcCM0c2r1OvYPBKM063bewdIaIBRKVFkexMuxpVO1zwxg3iiM5+D9jcsvtwZ8p'
    'I5ZBpoV/lKyztYMhC4KaCwVhpBf22HlqS/NlkMmz+HUiC1K2QZNCG6wsrpEWO85k8d1kFBCzvGWG75Lv9EdoqycfjjIdDgGYw6EM48y4uzIequ'
    'EE6HgJhUqlOw7uJxU9kP3+mHxVtqQrhsGOUFqVd4cfOlL/Cq588CnTz88Jx8mRg5xXCHV3JXVlvx1O4oZdJOxlOSuJ2x+j0GIz9XAYxBL4Vi53'
    'ulHh2v9JZ4gYruyW60E37LRj6dMd2Qn+HYvpUdHvmxy/ld5xAy7Udi1Qs/ojOhViU0ClnTxrageXQ+DSekE3e25/UK5UOZbc6a2KPkfPaL6SL3'
    'doNtbjxEZQkmiFQ7J1JO5bSdOU4HmIBN2o9+Io5Pb31jG5IwpDGwRjk53/LBLMCQl1WWBr9GOSj9zyit101iGAjot0xoAzXrKppQcfB+E8uK5s'
    'ZKWIXvzzK5GfSQQ9fAlE8/mpWCyDleMpZ6bNXObPE56qRqMcg4ljUaS+nC/nZkL1DSuxO2UT6K45M6B7VkW0zYdGlPSZPSyRMMopQorUfbpG/N'
    'qRmpWdILSkdJijTcp7VJsOJT10iMBaGnjTYkYM4ys6npREbmxW7n+FmaKjKBWwZX9dhTLjpRBatv9UISzK5Z+159SZun/SxxubmNUOe90+Z/3D'
    'zFfxeozsbf6eSDiJfgtmJQTOrKugrRzTMUpfd9C/Cbwf1x3zJNFR4fsgHfwKU9uWWe5kQASUKShNw+ye7NfxGgvJczRooCAnVm0eETEucx2IIh'
    'PYlfQyv235r8ckwXajo2TZbgC8QJV2M34BRJsxo//If1L/t+mJb3AGmHOeqfU1nJEg5p0WEIbJkjdptx1sT5KmxjM9Lz8Z/Jvlwy+EvnEdYWsa'
    'Y1YKR2Vp0w1tUf3ZHN9R5dAc32keMlmfShVLKsXg4HDJxDpZ1+l9m/caKpTfNH4j8GI+oPt3yGslDoRQTR4on5PgYcwrKguZNLXxOKkdNHv/Yc'
    'KANWKVLJ9vQe0wn2izfZEtWoezX8l+45/p1g/N5GYxIzxVYlpelEnq6dJ6XzDPd6Oc9NBUabb7cNpQvAM+ZiNO+vM6hxjlcKydlXVxRF2KMZDY'
    '5ESs46W2Wk7FVJJnpFE8BKKnkiKOTPKiFTix3SnXKQemgjZuOp7XOmvrZDDL2TSqmopqs8+AKblDiL3rCqxdZO32/nXEVuFpS1vuqJeabebMyO'
    '2/I+PStHI5rCKmledzs2gHlymnqeUBQVjmBLTM910cy0p2iW4Qz4WMI81eTSmeu+RAupCEvEibh+WKaXu0ava9CgaFcYqb9NvOrrCz3qz6fSAJ'
    '7MkSJRdl16VnZrzZ1+bOLFZ/PPeWnlbUbwL2vb64+KYCnMgqXK2hrP79qWnY1aAHI4Dc/opf92bfnPcuBVe5grfpUrr/VdRafhh6b8AoC/1WML'
    'veXAje7qN74St+GLwBE2nJBWmOJjSGeAqfREOa3j/SE6RCDj/wgcihqvvYRG3jMzrJekpYVNq80OClTSiaYEKv5+gYpfWIZ6mCxNajBLNm81f6'
    'rUtpjSkbnGz9/NTjgCsJ1d4FacFuCiLL54/89fXyeidEYkmBU8d65Ida1JaAT3AdhSu0GhhFQvt14GmDbgG+9IHDmCG/nwh79NWrpsWkmu5Jk2'
    'NCznOTmlltcux8McbZaVO6pnKjV5KqvG8kgTFhqlXBZuKEu8HbFcdBLHnjX4nTrQ7GL2tnXHjT0VPTow4fKa+6yFkOH2vWAgUHdqgxIXGMMmwJ'
    'JaUNE+GBQzDhr+g4jRUQCQ4/YrzYvndQZKDsXBtJuCiz/+ur4XKPY8ZGR6Gi1LqS0SqocBUuBKUH6obMPQqpl9TA+KhwRSsiSd+sJC1e84vX16'
    '8eEwj4MEeU2c6cb94Sh4H2CQc4ltWf/6Pl9Jd/RHn9p5KPuuru2DWNQ9s4JjllN4yqipFGWGkNDxX383DvWacg1+KZd01YumBs3QtXZNG+tw8J'
    'Q6JF4tmIakhVRmPFkRpSMZ2kMyNDPHSI8DMChMGDHNod4Cj988jYAJ1LiUGLUwyaM+BnNIe3aeySzXyNFW6pGe8lZaB/x3CKEqkjCr1N5vUxkW'
    'GNcXrs4WVmqX8k0Erggs3mnK6926kFYQiH2VLclTw0h+llVuMnRaaFPmZZY4+xUtjkD/w6bYfx5fgJvlXCNVX9LLSDyxMkrwdt/0IroPo/hvQW'
    'K+HjZuIfImzj3JcKdYy4sEOG80jq35Gu1cSFc04UfdnkSv1QkCq6RpLdt0dcjvBMMlek3JUSFqU4BJe+4DDW7EDrLEdfZAdQUcF/sfB/IIyXIT'
    'b6jYyPHvbW57KTjLg2dDc5qtuE1BLxjQqjz8QHU1VzaCBI81SRNx3uurztnsh7Y0Tat79LJsYi5oOgE5VyY9EbQNceAhYlmF5Jjoi0u6OjD/lr'
    '2DrjJwN4OQrTx8E3MrJSNITRCxvZMtTrlf2F3tmmcEexxP1tvn52THF0NfBbvUhW4J+wI8G6qZKR27LuX211fLRHAvPCuhJkYJiRIa9ZCgjGJ7'
    '2gFVzs+mtHheWN31/AoBt56HmMApptFs/+eO4MlW2XJfhQepZ2WvJ80aoJkE2I6i+wdUjMWzMNiYkuYUAjfcMkRv7QD8S3ByIUnwmd+CH1iF8t'
    'zJ2emz03d7iw2lgBaFm1r9avogDmKIfXapQ55RqcKUZdMvd9phdAT/PhddVGoDo8cFKDbgi98hgYviT9IDAms7hUWfOvFKbRyNkmt3a+dEsg3B'
    'aLK9JKyOVGSRqmHrCzkieKp7FfGVCi+TOvnP1ZVOz9+Smz7gqMD/8Cpq/ALZDY+PWo+E/0LbyG3a116hw6BUjm93pdXkKt024jbNQHjBB+WGs2'
    'DSjE3Qlgo1f9MLUrd4oL8W1Zn9TyRL/XOPp3ti2c7K8EGKySCSNxTbgyVjryawGV2sUCJ1ytVvwzEb2fXJ5ADz1+PAnbc3xqaiXB7TeaGGwK9H'
    'xubnbh5Ovc98nXZxfOzS3yj/OLr+JM8c/FuZ/RQxxHmot5ukfomV7sGKh3q3WoQNQ3OqFY4ZN5MuBds9WD8WewbPojPSdiItBe/tXpetc2HvVB'
    'qnVBWOw2fS6onoXaK3lOYVQveIynEZ2Y1WiORct1lIMrPay1vZR9Bh21WwENxErEJmn5PIxKyGNemYiLybOqVxfOvqGviiftXhEwWbQgkOubdb'
    'IXWOuiD+JZVi4EDWAK0xryF86EMdRnvrWcmz9zco5sbTAC3udYoGqdyjtSLwjVZ986+uza0WfrXH+62xDFH5+tH332wtFn38JgkvgceHr5JvHK'
    '3KtnFxJmwf3sexqoGpYjFpE7P542JVUlfvb06ZjbY8Jt9Jzq/lFeKCYPL+k1Kd6YUPdRiAg7/W4tKOlOQXYZcvoCAaU7DtmAiNwk1QSDdtjvkt'
    '2LhTZbsLIpvpyKovh2cFji5f/G2Z8QrlDFdLit4GmxiDdRp+ccv2ix8w8DOMjta9/gjYksuZzuxrcKeEmpHr+HgRNbIoBTyxCNkXYnz775FpDE'
    'uZ+9ef7Ma3MVjvrnsBjxTFbGkCHRwtdvV4TUYOZ+qrm2ZQWimNAm9ydUJ1BSawz1MSpfqFJ4X1JEHhYX2Bw8EHmMKJP/JtV05jQz8RQX9uhW3A'
    'jnqkGP0z32OKVoGhmZaOU5TeTw/pA5LvUTYS6HTcntwn51ROXHodx8ckISzwrJ5YufbuZD3Uzdn7evPLj7hmM0Witrq/32JbRYKoYdOaClFTvX'
    'PVymmH0Nvy7XA3T9KygWuORxUCKw582LbWYauMI9xmOhG36BGpa8C1d7QSi8n5FC8OjujGbOEqGIKefnT2H1wOXlc0f0/xaWl+tHuHznqet/k1'
    'aF06iobRYWdIMtVlUwFzEWfWyM72TFPYgbHtJeItlWX/gcO3q7BdzD8bL+Wbl+obru91ax/vpa0On3Zo5PFc2W5W7ncrXh13oc3S97Wehctr4L'
    'rgS1PvnYvbkw+9obs4hUAWABakvDmbNnXEIjNnRYbh+D1QiTUqPfJlserOrk7DlgHk+foggJkDr9tQt1X/P0ZW/aSGqo+WGAW1YoFscJqbRsyO'
    'fPzP/X83O2PldGfAjtWhU4w1UL/4svmr9PLszNLs5582dOzf3Mm3/VO3N2Eejv/LnFc16zfqXKPYZVUuidPSNGCAsiCKjq97xTc+dO2r2SI3R0'
    'v/wIlZTN2lrQW+3Uo4PR7lymIvYpCYsf83WKXhdnXzk9Z/WqlbUqOOJh6jCVxbnX5ha8Nxfm35hdeMv78dxb3uz5xbMgPC3MvTF3ZtER5s8Os7'
    '2r64GHYjCNd+b86dMl3V3eepWQVtP4CBb36uz504veJLvUT0b+t2qe8pMpR48qKQj1qjqDboSaOdbLtKuXCNjW6vrrdfebeCcSYxSkDNjkw5LE'
    '/ZSGlHFuqRFnKntQG7Mw9+rcwhzI0+c8VQEeLnTE0VNzp+dgskCtTs6emnN0Tbm5LEhqGKJvUyLokwEcTy0mej8ojFVFt/EBubdKRuymBQ6xll'
    'LGJjg6lI6aNnjZGmPBF12P6UT14pB3BYauASy1vci1T4lH5EBkMXKphgUjzll5x3XXZRw+8R4wgwy7Xg+pAiyn0+qvtVE8bjTbTTJ2Uq37tiNX'
    'rER/1spxGXSyc0nFfIyIufPAxrsS5lgAnauzvN1Ib9oROxE3DTeSF9rPw047Zzcu7Q6DFXnKa8AFLS1PiHz+BHp4gkCuX4hzJ7QrVcx5UKBwOP'
    'pNIXjAWusKBo2b5rEQubFXMXLFnY/CGHP29CKcMSYD1mje7KlTICCePv/GGX4lBqF39CBCmNxMhouRDgP0Eu0BF39RaG2AMZNkTFsEhuAK/rxT'
    'A5lGaUCQIS1iBGL9grVmY63zZ87NLSwiYTnrifHCAg7FI3k/mT19fu5c4UTpBFH2k2fPvHp6/uQiflL0Tp31zr95Co/publFnttMcIVSINXZtw'
    'tRhbqLuNNi0ZDuQSgLuj3ppCjWKn7p9R/CfazawdJ/J+CaiHBIfJq/4BifKjEfhdjKZZ55hzgBj5rrhSKA5DLIi0VDW0ifmnHhP4preGXn9N+l'
    '6cqK0QceVYxD6bdaPDmQsZf8o7+YOvrD8jPf+5tn/8vkc0eOzZz4h+p/v3Z943/86OjKEYRDbAUJ2pU/U03Lv8i8hpQGh5QXWPpSpJnZpLwzW1'
    'GdTa6ni5qN5OxrGiA0NhgtYGws4fBrggdSIoaBiLmud+DiautGMuVbGbGJIqe9ZplUwWrivMTC1aIQVC1gTQQUqUg13NWSNlLMaAkEN+h24QLS'
    '5iH1AU5scjO0BlS0H4BYxggGMmjfCRJeiABa0kCXY+s/wV127DfVRv7aquxr7ijOBKWSaA7NtfVOF90+eBoRnNFjvxmIx5H/0gGmhz9RkfhV1h'
    'SVmIMuMuqHmDPVkjkJ5OS1swvzc+f2NZ/BJleCtlL2mROBGy3Cjss6gTgoOcX/6SQ1kmF1eUo/BhSrqaIzJUhKQuorRexqKeJPi2nJqiKKLf43'
    'XYpRb/dcLIKeNgidXUXqjTVEj2Oril6pdaYNImAwM60tPeoiesZgL7m43hh1YrJTIgUleW3JSRaLEcFBUnSZ/2WxirbxkRDJwIBzIFOeXPSe89'
    'Aereswfvo6iKE6ETvhzZ45pZPEmRO0itici8VyI4BnQPQKRaddq94E9ITJGByLFudsKwb3geZipCU1VBIr3I7nTsuAidpn7+zCKeBoX3nLcyOo'
    '7aMh4OK3WgXTI0YPEeabRwYKHwwItX7X3m+hQ3CvrFkXe0qJYMQUSg7fAKSA0DmqXCl+ypXuSNG/M53eq/BRXdHBP8QrMVB63/uiZrfImBbBx6'
    '56wzCKsm0WraJTkfeH+iQHt8UXH1Fa7KLclZlzfiRyBB6dXjE4DjGUI83LfhA2fjbxf7lxEQ5nVgWagnZWZyZ59pPxUw20d8EzPmXIuD4tZo2p'
    'jgjq2HXmA+Z/xlOTWMRfU97cafho2puDcU7PvzG/6E2nEEtuWxL7FiN9TiJkEyDyvgbI0x5es3UZbOJB7o2T9crJs6utzjQZp74ip2b3F7np6t'
    'xNVNCm4k2Z+ZErHq9+eULz3tU1qYbdyXb+NoQ+h96OveErh8xOJPii0zz4jouYhqLFDqSil8EhJPRNPMKZs4uvz595LQWVyP5nhQsi/aD6CUuV'
    'F6ZWdImQvb9KGkfmuHd1f0cqxybhUCWKmbw5B734UukIj/1c0atpBEUpuRve35+dP6P0zt4aaQDLcC00ysZMs0692Y3weIG++K8y3TMZXTB9a1'
    'BUm+A9mGKvlTXCP8PPRL/ai/1udj4yopESuipJ51ZbnlixNr5XVWpL94bjm3GeQMEOK9CjokNNAcBo3fO4bJpCyQEVE4vNQBbHYg59GZHW1rGQ'
    '6ChmrsTIZsILYT/jF6YOfvbCHJe4XBWvQSQFmRSRy0Gd71l9uZOTWaeFWsh9JqU+HMDCJAnOk6VJITVPFvP0U0Cn16vVNlAFweUK6yhsP3TYlQ'
    '+lwF4LXp75fn5GAG6pAOaiTKylZp3+K278E6nikdPDHNOlJB1cYrbdogF730gNqS0j4F6abutX27UoI4etUBVxuToCKZOR4X8rv5QeydRhtb8u'
    '0oAUizHVnezHLeEgd6I5nyu7FzPAYoIyP6F8K3ygzbew2/31oMppvejW012ck5UQZObi4azFhf01IBtGQUO728NhOZS9Sq24ZBJeCdOSMGjhGg'
    '6qvBBmvxNx/YWaxSgqC32+mu7CuYzovbWwGTGptJFw7boWBBprJkkgPln6jHbWLe6e/Usvm5tlsRjJZCDaVJ3WLzG/vlKMrJNsgh2zeiQyV/Pi'
    '1GzEVRTNbp+KEM3aSkRG7GQ8o5VUPDtvr9UAHd7X/a5PWVKWsL6DaRYQCbOs8mDYLnJhb4gcebg2awnctfwUTz9/alEwlX4rYxy5Zy9lDqXc+5'
    'EOnT57cvZ0dfG/FctEXYvlZthpoHDVM5yzwrdbMl2j3NNG+bnSWjnsX/g5kJqS4CrRblrSOUz4oWV1daJBw3EA8vLRE6beAOBFgLFzm8Lsj+D0'
    'BcqRRRStpnBbL0+Uf96BC5HaWSvmNurmjYBcasBktAu37YZ02n17MC20TN6ztBJ3FYgr6WAtEpX1az057bB2rmLEwxl2JNsuWUl8MUYVbfNltN'
    'KHheRcv3S/wWomnDmJzQS2I45vw0jBT24T/kgQTiiLkUZbjCTMQo2mZWSrmIV5lJNqLIUd02Y7FaDcQdoFmSApHr+CuCQWyxQbgyHwYcJUHIuy'
    'c5c69Yx5Uinbykdb9RjPYJcKNYJWjkzX4xKQTEqEYpK89zEzt3FzZ8pM+kwtDYaVji4GApUfuhKr7JQXIlG5c5wxUeCIlAtsibLlrVje74LPlv'
    'XH0bkEboh60Or5nH3OImWUjK7kHUdCZtwZD2OLFNd2IoXRim1XchpvQxMV28oUpkccKNlPTNxX3chppiP/4UFMB9MB8FiwZsqvklejsZOHqAdI'
    '1QFoPKRTUC7pt7VbGQ78VyRmlB6tqCwmsuqHws86Dmnp0Q2A7MGBFRcK+bmMQy2doYnxy7rjHW+J8Mvz/ETmzR9NCSosqGV9c5Fj88s8lPqpRL'
    'VLk2nmDmuHSd6mjnJuKMAW6LAItulfQC+g5eWfHhFBzyKcT+yHMo9ZN7u243bwkJOvijKXaFwUq0tN18cV5qCubTg5KHGXiCaSA6NKK8R6mS9E'
    'weWiHZlvODHSMsmvIw0cek1jbiL61TnBZq8VGFHlEnbI1zDUE1g+cb4wT4FzmnQeaJLWZOiFPiYOJWSwbq/oahKbpmwit3zUOeZga7HrZltvKH'
    'oTabgekr+iK7CG0i6hnjNbODX1obaPkCuTgdVBQUiZQMN/POchifeUtGk/Y2t19BBrXlYpMi96JvRq4kkxdmR6nUtBm+TdZ7nKhUqswqYrkh6f'
    'td0ThOwnI+qpkxW4sF5wyNHu24wGK+QQU5WgGxnPi/ztKGriBKlVz/p6QO+R9HsvW0JdcUTAPWzkw/8VZISbxMSihk3qncLJ5LdsXHO9VnjqfC'
    'swVr5LNesuiICEgkCyaXE/RzQA7mjGMOtGlvWhQtRu5HCIEG4RapZ+udFsBYkQoGwTXbhz0a9SWylyma64h6xjqMURjnYif/D0RB7oRFqZiEQZ'
    'MSXdcIYUd16uLL2qiKGOp57BFwaTIPyQjOPco7KKT0/zt+E0Y5txnuMRshalBQw4cxBZSMTt4iiQoXhXdIyGMFmJWNRCRqKirEtPkZqXM+0B2Y'
    'PlnFyUDCn37F7a9+SiwczZWUuIjgnxCnG/d2tu4zhsJkOZdcE8LOvF/q+fwzNjjJdPdIkph+FJQ/kpKOovrkwjMb3eX1sPC/gBxnNTViHKAiIy'
    'BGW72LAeU8+AEfN8SkiQdBjrpZrr1Z5jtdoksheF7lztTq/ZaI7NAcohGnwXNpxyZcWiovZjRmxgT14zJDcYhwLicHEjR6nNESZQ6pOKMGsafd'
    'L+PQpkdQXUysT8OFZNqdSlYfBwtbiw8y5lulw221Tomon72OVgJskXTndyO57oCmcK6cUcnatrLcn7Tbu0CJpsrCrlUNZHHqnCuupS1TtieJ/w'
    'rRyHe6TykFQutZMqbHEy5hP5JKGLizfhBAiwq5iOp9W8UA5X/edf+Fv9SpH6f9LEu+4WzJjY7XF6JErXW6Z8lIgeIs8tLGE1uCIqiR2MXXPbKB'
    'IDzGVOIPMiE5YrPRWR9CLkEqkp8Qwc0+C27yS5pktLGUNAuoOxeYIHLC5VgJdNjUhwubsJ/b1MlDXf7gUXu83eVfKfcNpywtDJsjyJeGD7lR4c'
    'F0q6wSvzzMfxhjAn0Tp46NiD/4yyoYeIgWOSk3KHiFqirzQUJ9NkJz1+fipGkE1lJOzMWEJfe52e30pwP4jF/ygxXvdVFcEs45JPHjNAt3yqLa'
    'll7h1nHEuuOE65MuEiYChihFcAuwhM4ixNxge9BNr74haiYEoHpUhxVhYxkslSVooP3m8wmYc3/JfhrcEe5jcwkpiS+x0me3XkWR3eKXEykVuU'
    'FIHSsXJ62F3Os3qL84dgypDhB+WYGg5rxrWDhGMwPeo2qAp0vBeiFvqJCLC5I80AJp+quW/xYtDz8D4liL1LiV6/p8xFOmOWPzQNxWJafupeRf'
    'HYRj2IreTEt5R/d0sHvhaund8NV3jziSskzcnW9BEpJvqIGJ6hlhOb4BjMk96sG44E6No9w6ywXuBT+zqeUQceZqQ0PxRVjkw6pmkKSJh5NgT2'
    'wHsW4FOSStXlCSCRQHKosmmdUkYUEjLDC/e55+Cz9FjWx/GSSsqbygmLRxzEisqjPiYTRjYXVPevCu/VXNEJluN7NwhX9zdV21iCMSg4GZOkOy'
    'cdpTaOYFzhveFEeZGcii/wdzMIKR6dYIsP+S/+XEyEhsd3tCpRdbTWAu6NCM8sRon9goxUCZlgn+5c9s5heOgokd6HEHWaX7GSz367z8hTttZm'
    'QozSZuTcp8Q8GzkGilyXRxjMjiozwvfyrO5hnOQEsVBm1JRVWnkAfCITd1L39Ac+iZKMckRbJQJZKq1w0Xm9CMbVkNmOgp13Y/Cn4W0ue/Ue8a'
    'F3RVY6u8CiN/hfWA5rsMnpwPgnlSDARpzsn35vUsjIA/jsHn4BfNF9nbEFlm7bgwYPuJwBs7Nlz3YLEKzgXeSBsb7BTRGrQmzyHhfnGnzl/f25'
    's2eOUrWEfxZpw/YwcxkVLCAWp9653IapfQYzR45ts4JoYA41aWQVWZ643Oleur4edIGv8lvXsdIMHKbrQInDVtDrBd3r4bq/dr3TW6UEJ5Oxzq'
    'ITCN1NH32hpAX7QvewFK7ZgHn+vGmQyLCgA8JsByHJXTpo/7d8Nz+jXeOiEtskrWxZ8o7dEYz01xu/ITmIUiLeFXz3LqWq20L4bcofIA9tioCl'
    'HcqeiG++BFjQggEdylh9Y5tefoENxccIHyrGAd3cwaVtwx+Ea7DSneE/we9tfHjP42pwJdfSdln+2pJ9GHnzShRCpfD3PodWbVuCDWa6i23SYP'
    'NFeznU9zYjPzT4EHq9iTLkLVFQZEfIfwzKTRoEnsNCNlk0EQ8Ial/xcm8hXIf/yNPB0Z6eRvs0JnHRMqZ/yb5FrHLKid+LIrErMgA36Wvrqs8z'
    'wMW+362jwSqQ/Q/+yDgGW/8A8ypWmFIAqg/fk2cXUZOw4PPhbUxViU8Qv+nZPTw5EunK9nTFNSunkOC+ZeZViPysXEECURcgO5FIJNKP2dnH9K'
    'wJfr/XWUO9Mnzut68W2DcNJFbugxJuy0cFyjaFOyHTTR01flW1X/UOwNL4fRQemN+jRa5G9mjtyVXOXJHAzj/OKGQn4MAWZk6Nxxbnuv7lqvA3'
    'LcTRTviGGhEfR6i8YVupl8wWyulTb+P2Mozq9VhzldWBvMKJit9qedfXkRPs9EOveAILBXX7rHO7Lu53kD/W1nvX68E7QQu4QZWT5HoMCgDnbS'
    'DGuyJHKl3TMAiS9uIJHA4uupsA0et0f2zhVQL/f5dKTG3B6K5r7zq0EFpE60q7TtyAeue43hxXGeperCSwvEPaY9t/T8MskQXOFfOtfUXRTdmf'
    'ffsPWq3TbjTrAd1q+DGq+ButDkjgVpoZ/UNC3KliyZsq2zmJtK71C5O69q8UjrNTjdW3/iX1PV1M7jYESQ/tVyZ1+FjnAbeo7hnh0w1WpyKbgq'
    'zMHuEbKbiZ9bO4ohi+Dd990SNudtvJ6D3gMQ1y8vSWSq1FKMqjyfYSrzkFQqsfrirfGLf+mdvr+lKhXqk2M52wxAs5XNgDaNDWmC3S6gxLTJR9'
    '+EJ2ln8UVDydufWae7DY+6V4TV01J0qSLoeKFWqSebAczf11pDBOQ7rr83oTuF7MqskwT20g4J8BuQTuZPy7zisVeR+1rL4SOmoDdATA78zdt9'
    'PephxYPSs8auJmqDvxJacdFYdaZh41r/Po40gwKWYnOdeptWq3IkY3HyY2FIkFpSEooUtBIpRIxKca5aKYMUg7BroGycC/KnFxYSG+I0lwibK0'
    'Pqwb/GHcsYRixm3FBlt3UQZ+vAN/fsicLd1LcO/c4quKGNv3sM4Dskh4Jd0j+XwTHm7HOeCyhYWMuTgLrRZAZaRL/Pv7uMSNkVV9gadsWk4Uss'
    '5vPE48Fd2sXOBOtKswb76HWETFVXeFTi4R9YAX8ojD+iV0fNfAM3s2TBwJf/CvdqLU9eRd6rGuY9dWGnkcF1sgmhu5chOai6Vp+2Zdain9G9k7'
    '43k7H0t+JYlP1drR6SPDjQ204Eqt6ChJEudT5ArHjcsaemneHRaWim9SPTwi+Q66yisBGvTd+txvVvthQFlQqbBL1P/LMyA4/uAFzp+By0RiXy'
    'UnzphHImU6g7NypeThV8iiBO3+WtB1pHmVrIM4h6mZUq7J1CYV6pf4HMpvjU+iZJd6utYV/IjmwgXi4Q933hNt67TsPBbmRDno2HsVeS0xvaQk'
    'IfFEH9n59oRrrEQoHdIFXrib6ET5bKCBynQrK7eyR2pR3vx1XZp196PBpNW5ODpMyKfrt4rR2dR0eijnVzjgsSCnS5OZPyVldvr0Ll55w/eHHw'
    '12TWbe2j7RRyXZlK4txq/X4V5uBF3E7MT1UAlt7jZH6kL05YFnlcOCJO4kEi5OE6zM03Z88Wjn+e+080xsWfaBps9ST7Tk7/IeaZGUqMJdP4pD'
    'XfNbcLX73Yd6qg14F8Ta1fVLi0qWzMd1z4mK34TmJDYrPsXKM8RkR+DAmt/u+y3hzV45jBzbesDyeKk/HbNoJpVo0htWtoAU1JGepyPdCJEjCk'
    'ywhTo4mjmKBYlDx/PFaZniXGPLrHEIoVh6rhwzqnL/7omhc2fW3e/wov1MI/qm7Ost8gIEyf+arMmaFG170MYP136vyoNekeznTE4Y5CZsKKXl'
    'WtDUfo9dKqTE9qLHxRn5CNkpZcZ6WSZy/PEbKBc+l8Si4y7VyZdv1qXrGDj52hXoauxV9EW+C3kcYMhzFadRWxlOSqzveIQLJM2USb6KpkpBmQ'
    '9D4GDYY6Z1QTBkqp8pK9HxWNh/ViDLtSdfVqnXFAXNxeM2qGt5+UQEmWbifqloo4sr0AByZMabzhUCL6Aps3HwqPEstECfxZdIltUWaDMjL8Lo'
    '18ZTUfbxFGWTmcN9IPj+86lztOChSw2HwQ5+O6SRXEzmo5VTRuIzHQNLRpPAZCVSlemK9XcyL+ujl6iSdIfqGCq9fUzbymb7Zs11p+RXCORUBm'
    'jmgxKFEufhO7SkKAAWYZ58q4p53eYWztFe2GQ1MmsW42IILbnzTkAnXu8cf6M8YGugDatNMemzmPmlmCsQnbcHplPtdQppWXRiO5UgRz+Bew5S'
    'xK9th5hj8EiYfFj8SLMbmNY+FlGeIpJCJJ18aIWKLRtHBp+lC9PCuaLrFs4tm2R8OSHXhqAa2EZ/dhYk4xA8/JmPRZARLhwmr5Bs9dL8u1Y7/V'
    'adTHjCoCmL1UMHFJTFfhMK7xnjLCdOpx2ekp5H8czJlnXknr5vdgjPaeMshjmG1MWEL61TokEqXi1PA0El1dqosmPlMNSNFT1dabSo+LlVl0Km'
    'ny1xlmdRIiHKGx3XTMbNitgv50WYEdkRuC/6t9FZ9KcR8CswpSq8fXlmorUrPy69Epww/52a8BZDkzklsveS93y2kk14p6DaiUv4bNIPzdg/fB'
    'fD1OEFxuDgzeDB873hLWz2+fC29zxqnDCy5C55Sm6aqrfIuzEfCI3yCP12vcqR5Nf08kZGSSQaYEPfMiH78zD41oQQiSUX+3BAqOCVI2/XY4s7'
    '6343lJhTFXlNdQzSh2/4rRbVIGYNODmhV7SM2RJ7KH6Q8uFGtbFFnteoUrfMrRo9iedRrfChduikIw+LZrW26vcSEl8IgMmJa7p8cml3Rq79gT'
    'zT0QUKXVzucaQZ6onZv+WmM6Rpxwh2Q/0r4LiB8IO7HJY0/Ef0o4F2t4Y3MAQJevmCQ5cA+0mxmjvGmRS17iA3PbBpWezVMjpMwb80tfZd8mKm'
    'xBKkG+Ywta+Gt0v81w4xbhgTh67KsQC7kkz3QQlCyGeMSngN36V2ezhaKT49fEz4oWYE0ESoD2+WKP6JffrlqACxTXhCPxLd3g4wFUZNOZe34J'
    '+jb7xx9NQpOX6732px82WFtulfl5QuXIJazvMDtCSkzcU+AzhQD/i9Yw06CYAxGAC3S9lAtE5VICIs+7YnoiFQD8+mDgQbpgm5ObwD+LqFnlew'
    '9TQv3PttJxJ9Iv3Vv4QzADhBnd33dAQe3hYTUhF5egAg4ju8/210doTpICIZTi4hfnV3/ctx3yo++YWlOE8N1KnbaQVMfziIhamQMkBVohjV2H'
    'HfGv6KC9HJ+2tPnBOdClA8gFyhhMB7DKAYDJaBn8iYZT+U/rLaHJlK2W1X0J66HtR6pMVMUCoTSxliNA8yfgUAYIlSvaTU7ItTSUPz246HlOtX'
    'AIyQkUWfk5GXXB3J28LsKCunekqH6rrRcntHHauk4+ZF5Pw2ygHuHshxaRGHqY0Wzw9u95ViPMq60UZjA0GMX0N9WIy1+JbzhIJzkUTCydWI+S'
    'ILgTBgdYLGyAhQHRrv4uBb7eIWVlkLzoJuzfjxZXvT1Jka3gjjEsqgNOsUT6kL3cC/lOBZlqiLpcxivNhaq4l6XwFmfFgQu8xZsDGgxF8LSHOu'
    'gzy5YwQYpbNu0xiV9IQpo684x8otNYZReStaM+UiwUTU8bUWc/UrtSBVE2WtImDO8l+ZQDGGkOoPhaU5wKO+RWN+3iCiR4CH8uhmLCkZXZ0Faj'
    'LQV5XHmRH/TdmQBHvw07M0nrOUp1hIpFCO3uVYVbKZ6gk7zG41d2QmcVYyiLTlMVZnLOpfw1LbZ9NqZJTtK+cdxhfzrXy2MoKfX4Jh5kAOflFK'
    'QMZzTgPIf9vObXwQaOwwCHQ/JblWx/qKVtHtEa1Ouu/2r5PCiIQVSW639GMbxRPO4CQj0HUuaTBLMFk8YiwUpbRFTY+YOULWrTD9GvQdOghCm4'
    'M/UbhsLu3JQuPEwPq41PYJqgApS8oNkUcJcyKQHLcJ/9/h9FWbnKgoyqNiimZjQXT2fHkoCB452fBf5N4WGWLJvy36uT+077wTPAqMx2za8SXL'
    'ZerVnpwYbxYQSqkVNfp5MQHy6I9K5qbHXGkp3Nd9C+g5dYSVh5CclQcHviNSsiY84UcaT5zoZUbfn/znKffh/g5TD9qRSBgagYrYjvGAoig4Ql'
    '/kpYD9KidL1aratx0x1SgHI0tc0UzMIc7KLzlmgSHnosF3iqapVPoPJSag5Yc9y56vlX9Icv1QSctmqAMjWb309BSHMe6BIhtna67ZHIwJn+7E'
    'yCSnhhv+kkxHnGgf82wmpTzYlNZLTlnGXZhZpWy9tmBED0Qlx37UxaRKCoqPw0FX6NBsRH8/M+MCTRTrlEESDGovvjKJvAJF7GjJOWyMTDjU4b'
    'Opxwg1KcSJYGCOThe0yWuMTgfWWuslBGbK+V9qtuHf7/itfkC8zuMbQQSIgpNlLzogClUR03nApDLOfC5kEkyKB9DmFLRis5JhAIeSqsg1Lxk8'
    'kjwtPTGubXimnZdawPTMVKOyqDvisvtCpJe8U07MKxVLdkXTypsfh9fwCNJZjTPHmCv3CyWMSWleIr/Smay8ZKUc1RBlLq4ZtoY7k3TBeHKXZg'
    'jmBsrFDBMJuLJNfi5bRAd3OZ832pili9ADWRrHxBYjiSURNtwjI+/R72K97MWdv7YGXwmvFjofRxBn+LfAInkkogBb540wam4eHT8CWEG92giC'
    'OvoEFJIpcjHNlzAvIXZ5HLQTSwq7HFCV6HcQ8VGlyaTOXNiskfpesEbhoVeiwkFuO/r0lPLH5BFc9g/Y0yvOlJwzMucmu2xfcXNrqq1gSIpFZF'
    'QyoyVWdOfzdzDuUpVgwbBXnfTrZn1a+1IlocD6C1PF4srogQq6E0Epe+rF1DAUQX25qonRtaMdM5MiTjXl2/wBMQxF2eU17q7i2UsU0S4VLRDm'
    '+amplQ0nd0WzJB0B71S8hMfjp0NKUgxz/F2u0wPYpFkEXeGVeC6uuF7M6Ky69mbF4miSPHel9y750n7BNelADrNcEiOvVo/Eshui0MQ2i3R70p'
    'VRqMHYqzdWd01VnaBqDlumS+oDLr6wy4IfTiXuXZnpYbmJfA+64VImYqzvthnlKI/XuRj8mVyPt1lXsKuvEm8ock1WBR++Fm0fRH0mqBQSJ65c'
    'PhlKlEb9pvCV/KrEgskD4Ql93xPzIsfJW5R18n4ZM5wvt2m7jLnI5BI6vjPzwXUIKT+Fa05Rhyn7VZGJ1bUqqdcS1adPEf+wEP9PajLcKXJRIx'
    'VZcRZNoTQlsrbLJieVp7Ik6O9MZVOshN1PD+bjfjCTQhy1cpF1/2o4M61feTW4DRuNxGpx3lEPH9aDVs8vUGuNN8LfJe/4dLG4X/aRCAE7oDbD'
    'juIBtTpyxPG9PCPmueLgHyxXfCoRhqwDVYnEydgOxGY6XmOiPHlkWWP5eDEKcCXWk0jQkdpPXJkQ70fUL0vtx0qtG++EvpbsWIge3/o3ohRZFM'
    'iEEGdJp5IYZPo4445b2BgBm5QzmfxSFSOF71Z0f+9m0Ku6Jqf2JxpMj2pNiVPNoRUw4k2vONKZs9pL07kk92qvNB6rGvvEClJ9evTSjh4KFVWx'
    'u/XErpKEXE4lNpNHro2NHDZbIgJGQ9MRSQN/o7W3uluqTL8QIyWSSJDPbu54Wi5uOfg3Xp/Qx0vW5b4W9SBiHrRqc1T7LMY3wFOMM6RwLo59o6'
    '8cgW/IOJV5fLdqxwoKMVYhnIU5IkSEEaWR042Vjf8PLmag0w=='
)


def payload_patches():
    data = zlib.decompress(base64.b64decode(PATCHES_PAYLOAD))
    if hashlib.sha256(data).hexdigest() != PATCHES_SHA256:
        raise RuntimeError("Внутренняя проверка патчей не прошла. Ничего не изменено.")
    return json.loads(data.decode("utf-8"))


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha(path):
    return sha_bytes(path.read_bytes())


def patched_bytes(name, original, patches):
    current = sha_bytes(original)
    if current == TARGET_SHA256[name]:
        return original
    if current != OLD_SHA256[name]:
        raise RuntimeError(name + " отличается от проверенной версии 5.0.1. Файл не изменён.")
    source = original.decode("utf-8")
    for index, item in enumerate(patches[name], 1):
        count = source.count(item["old"])
        if count != 1:
            raise RuntimeError(name + ": блок " + str(index) + " имеет " + str(count) + " совпадений вместо одного. Ничего не записано.")
        source = source.replace(item["old"], item["new"], 1)
    result = source.encode("utf-8")
    if sha_bytes(result) != TARGET_SHA256[name]:
        raise RuntimeError(name + ": итог не совпал с проверенным релизом 5.3.0.")
    compile(source, name, "exec")
    return result


def env_values(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
    return result


def write_atomic(path, data, mode=0o644):
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def compile_sources(agent_dir):
    for name in ("app.py", "mail_assistant.py"):
        fd, pyc_name = tempfile.mkstemp(prefix=name + ".", suffix=".pyc", dir=agent_dir)
        os.close(fd)
        try:
            py_compile.compile(str(agent_dir / name), cfile=pyc_name, doraise=True)
        finally:
            if os.path.exists(pyc_name):
                os.unlink(pyc_name)


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=str(agent_dir), check=True)


def wait_health(timeout=240, expected_release=None):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as response:
                data = json.loads(response.read().decode("utf-8"))
                if response.status == 200 and data.get("status") == "ok":
                    if expected_release and data.get("release") != expected_release:
                        last_error = "неожиданный релиз " + str(data.get("release"))
                    else:
                        return data
        except Exception as exc:
            last_error = type(exc).__name__
        time.sleep(2)
    raise RuntimeError("Контейнер не прошёл /health: " + str(last_error or "таймаут"))


def api_request(path, key, method="GET", payload=None, timeout=60):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        "http://127.0.0.1:8000" + path, data=data, method=method,
        headers={"x-api-key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail", "")
        except Exception:
            detail = ""
        raise RuntimeError("Проверка " + path + " не прошла: " + (detail or "HTTP " + str(exc.code)))


def check_mail_api(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки.")
    status = api_request("/mail/status", key)
    if not status.get("configured"):
        raise RuntimeError("Приложение не видит настройки Яндекс Почты.")
    if status.get("send_enabled") or status.get("smtp_configured") or status.get("permanent_delete_enabled"):
        raise RuntimeError("Проверка безопасности: отправка или удаление оказались доступны.")
    for path, field in (("/mail/rules", "items"), ("/mail/review", "count"), ("/mail/followups", "items")):
        data = api_request(path, key)
        if field not in data:
            raise RuntimeError("Новый почтовый API не прошёл проверку: " + path)
    live = api_request("/mail/test", key, method="POST", payload={})
    if not live.get("connected") or live.get("messages_changed") != 0:
        raise RuntimeError("Живой контейнер не подтвердил безопасное подключение к Яндекс Почте.")
    print("Почта и новые API работают. Отправка и окончательное удаление отключены.")


def main():
    parser = argparse.ArgumentParser(description="Релиз 5.3.0 — тихая почта, правила и контроль переписок")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    mail_path = agent_dir / "mail_assistant.py"
    if not app_path.is_file() or not mail_path.is_file():
        raise RuntimeError("Не найдены app.py и mail_assistant.py в " + str(agent_dir))
    patches = payload_patches()
    originals = {name: (agent_dir / name).read_bytes() for name in ("app.py", "mail_assistant.py")}
    patched = {name: patched_bytes(name, originals[name], patches) for name in originals}
    current = {name: sha_bytes(data) for name, data in originals.items()}
    already = current == TARGET_SHA256
    if already:
        print("Релиз " + RELEASE + " уже установлен. Файлы не менял.")
        if not args.no_deploy:
            wait_health(timeout=45, expected_release=RELEASE)
            check_mail_api(agent_dir)
        return

    names = ("app.py", "mail_assistant.py", "requirements.txt", ".env")
    backup_originals, modes = {}, {}
    for name in names:
        path = agent_dir / name
        backup_originals[name] = path.read_bytes() if path.exists() else None
        modes[name] = (path.stat().st_mode & 0o777) if path.exists() else None
    backup_dir = agent_dir / "backups" / ("mail_features530_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name, content in backup_originals.items():
        if content is not None:
            backup = backup_dir / name
            backup.write_bytes(content)
            os.chmod(backup, 0o600 if name == ".env" else modes[name])

    deploy_lock = agent_dir / "data" / "reliability_deploying"
    deploy_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        for name, data in patched.items():
            write_atomic(agent_dir / name, data, modes[name] or 0o644)
        compile_sources(agent_dir)
        print("Код релиза " + RELEASE + " проверен. Резервные копии: " + str(backup_dir))
        if args.no_deploy:
            print("Docker и Яндекс не вызывались. .env и requirements.txt не изменены.")
            return
        deploy_lock.touch()
        run_compose(agent_dir)
        wait_health(expected_release=RELEASE)
        check_mail_api(agent_dir)
    except Exception:
        print("Ошибка запуска или проверки. Восстанавливаю прежние файлы…", file=sys.stderr)
        for name, content in backup_originals.items():
            path = agent_dir / name
            if content is None:
                if path.exists():
                    path.unlink()
            else:
                write_atomic(path, content, 0o600 if name == ".env" else modes[name])
        if not args.no_deploy:
            try:
                run_compose(agent_dir)
                wait_health(timeout=90)
            except Exception as rollback_exc:
                print("Перезапуск после отката не прошёл: " + type(rollback_exc).__name__, file=sys.stderr)
        raise
    finally:
        try:
            deploy_lock.unlink()
        except FileNotFoundError:
            pass
    print("Готово: релиз " + RELEASE + ". Откройте /mail. Новые команды: /mail_review, /mail_rules, /mail_followups.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ОШИБКА: " + str(error), file=sys.stderr)
        sys.exit(1)
